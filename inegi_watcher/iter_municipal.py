"""Totales municipales desde el ITER (respaldo cuando falta el tabulado CPV).

ITER 2000 (verificado 2026-12-14 para 12 y 20):
    https://www.inegi.org.mx/contenidos/programas/ccpv/2000/datosabiertos/cgpv2000_iter_{cve_ent}_csv.zip

El CSV trae una fila por localidad y una «TOTAL MUNICIPAL» por municipio, con la
columna ``pobtot``. Es el mecanismo alternativo: el flujo normal (tabulado CPV)
sigue mandando y esto solo corre si el perfil lo declara y el tabulado no dio datos.
"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root, write_progress
from inegi_watcher.territory import require_territory

# Patrones verificados de datos abiertos del ITER (por año).
_ITER_TPL = {
    2000: (
        "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/datosabiertos/"
        "cgpv{year}_iter_{cve_ent}_csv.zip"
    ),
    2020: (
        "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/datosabiertos/"
        "iter/iter_{cve_ent}_cpv{year}_csv.zip"
    ),
}
_DEFAULT_LABEL = "TOTAL MUNICIPAL"
_DEFAULT_POP_FIELD = "pobtot"


def _ua(profile: Dict[str, Any]) -> str:
    return str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+admin; iter)")


def iter_csv_url(profile: Dict[str, Any], year: int) -> Optional[str]:
    """URL del ITER del año (plantilla del perfil o patrón verificado)."""
    terr = require_territory(profile)
    tpl = str((profile or {}).get("iter_csv_url_template") or "").strip()
    if not tpl:
        tpl = _ITER_TPL.get(int(year)) or ""
    if not tpl:
        return None
    return tpl.format(year=int(year), cve_ent=terr["cve_ent"], slug=terr["slug"])


def iter_zip_path(profile: Dict[str, Any], year: int) -> Path:
    terr = require_territory(profile)
    return staging_root() / "iter_csv" / f"{int(year)}_{terr['cve_ent']}_iter_csv.zip"


def download_iter_csv(
    year: int, *, profile: Dict[str, Any], force: bool = False
) -> Path:
    """Descarga (una vez) el ITER CSV del año a staging."""
    url = iter_csv_url(profile, year)
    if not url:
        raise ValueError(f"ITER_SIN_URL:{year}")
    dest = iter_zip_path(profile, year)
    if dest.is_file() and dest.stat().st_size > 1000 and not force:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    timeout = int(profile.get("download_timeout_seconds") or 600)
    req = Request(url, headers={"User-Agent": _ua(profile), "Accept": "*/*"})
    tmp = dest.with_suffix(".part")
    with urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            write_progress(
                {
                    "status": "downloading",
                    "phase": "download",
                    "label": f"Descargando ITER {year} (respaldo CPV)… {done}",
                    "progress": min(95, int(100 * done / total)) if total else 50,
                    "bytes_done": done,
                    "bytes_total": total or None,
                    "url": url,
                    "source_id": get_source_id(),
                }
            )
    tmp.replace(dest)
    if not zipfile.is_zipfile(dest):
        dest.unlink(missing_ok=True)
        raise ValueError(f"ITER_NO_ZIP:{url}")
    return dest


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split()).strip().upper()


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _pop(raw: Any) -> Optional[int]:
    s = str(raw if raw is not None else "").replace(",", "").strip()
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def extract_municipal_poblacion_iter(
    zip_path: Path, profile: Dict[str, Any]
) -> Dict[str, Dict[str, Any]]:
    """{cve_mun: {cve_mun, nom_mun, pob_tot}} desde las filas TOTAL MUNICIPAL del ITER."""
    label = _norm(profile.get("iter_total_loc_label") or _DEFAULT_LABEL)
    pop_field = str(profile.get("iter_pop_field") or _DEFAULT_POP_FIELD).strip().lower()
    raw_ent = "".join(ch for ch in str(profile.get("cve_ent") or "") if ch.isdigit())
    ent_want = raw_ent.zfill(2)[-2:] if raw_ent else ""
    out: Dict[str, Dict[str, Any]] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for member in [n for n in zf.namelist() if n.lower().endswith(".csv")]:
            reader = csv.DictReader(io.StringIO(_decode(zf.read(member))))
            fields = {str(f or "").strip().lower(): f for f in (reader.fieldnames or [])}
            f_loc = fields.get("nom_loc")
            f_ent = fields.get("entidad") or fields.get("cve_ent")
            f_mun = fields.get("mun") or fields.get("cve_mun") or fields.get("municipio")
            f_pop = fields.get(pop_field)
            f_nom = fields.get("nom_mun") or fields.get("nom_mur") or f_mun
            if not (f_loc and f_mun and f_pop):
                continue
            for row in reader:
                if _norm(row.get(f_loc)) != label:
                    continue
                if ent_want and f_ent:
                    ent = "".join(ch for ch in str(row.get(f_ent) or "") if ch.isdigit())
                    if ent and ent[-2:].zfill(2) != ent_want:
                        continue
                mun = (
                    "".join(ch for ch in str(row.get(f_mun) or "") if ch.isdigit())[-3:].zfill(3)
                )
                if not mun or mun == "000":
                    continue
                pob = _pop(row.get(f_pop))
                if pob is None:
                    continue
                out[mun] = {
                    "cve_mun": mun,
                    "nom_mun": str(row.get(f_nom) or "").strip(),
                    "pob_tot": pob,
                    "cve_ent": None,
                    "sheet": f"iter:{member}",
                }
    return out


def municipal_population_from_iter(
    year: int, profile: Dict[str, Any], *, force: bool = False
) -> Dict[str, Dict[str, Any]]:
    """Descarga (si falta) y extrae los totales municipales del ITER del año."""
    zip_path = download_iter_csv(year, profile=profile, force=force)
    data = extract_municipal_poblacion_iter(zip_path, profile)
    if not data:
        raise ValueError(f"ITER_SIN_MUNICIPIOS:{zip_path.name}")
    return data
