"""ITER CPV (o CSV OLAP fallback) → molde viv_servicios_vivh (mun + Nacional + Estatal).

Porcentajes = VPH_* / VIVPARH_CV × 100 (1 decimal) — mismos valores que el OLAP
«Viviendas particulares habitadas» (energía / agua entubada / drenaje).
"""

from __future__ import annotations

import csv
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_servicios_vivh_fetch import (
    download_cpv_servicios_iter_pair,
    expected_service_paths,
    latest_servicios_iter_paths,
    staging_inventory,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_servicios_vivh import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    SERVICE_SLUGS,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_GEO_STATE_RE = re.compile(r"^\d{2}$")
_GEO_MUN_RE = re.compile(r"^(\d{2})\s+(\d{3})$")
_NUM_RE = re.compile(r"[^\d.\-]")

# ITER: numerador por servicio / denominador viviendas particulares habitadas c/características
ITER_NUM_COLS = {
    "energia": ("VPH_C_ELEC",),
    "agua": ("VPH_AGUADV",),
    "drenaje": ("VPH_DRENAJ",),
}
ITER_DEN_COLS = ("VIVPARH_CV", "TVIVPARHAB", "VIVPAR_HAB")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _metric_keys() -> Tuple[str, str, str]:
    try:
        from amigo.mold_maps import role_metric_keys

        keys = role_metric_keys(
            TEMPLATE_ID, defaults=DEFAULT_METRIC_KEYS, min_roles=3
        )
        if len(keys) >= 3:
            return str(keys[0]), str(keys[1]), str(keys[2])
    except Exception as exc:  # noqa: BLE001
        logger.warning("servicios vivh keys CORE falló (%s); defaults", exc)
    return DEFAULT_METRIC_KEYS


def _to_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s in ("—", "-", "NA", "N/A", ".", "*", "**"):
        return None
    s = s.replace(",", "").replace(" ", "")
    s = _NUM_RE.sub("", s)
    if not s or s in (".", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _pct(num: Optional[float], den: Optional[float]) -> Optional[float]:
    if num is None or den is None or den <= 0:
        return None
    return round((num / den) * 100.0, 1)


def _sniff_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample[:4096], delimiters=",\t;")
    except csv.Error:
        class _T(csv.Dialect):
            delimiter = "\t"
            quotechar = '"'
            escapechar = None
            doublequote = True
            skipinitialspace = True
            lineterminator = "\n"
            quoting = csv.QUOTE_MINIMAL

        return _T()


def _read_rows(path: Path) -> List[List[str]]:
    raw = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    dialect = _sniff_dialect(text)
    reader = csv.reader(StringIO(text), dialect)
    return [[(c or "").strip() for c in row] for row in reader]


def parse_olap_service_csv(
    path: Path, *, cve_ent: str
) -> Dict[str, Any]:
    """
    Parsea CSV/TSV OLAP post-limpieza (fallback).

    Col A = clave geo, B = nombre, C = total viviendas, D = disponen del servicio.
    """
    cve_ent = str(cve_ent).zfill(2)
    rows = _read_rows(path)
    nacional: Optional[Dict[str, Any]] = None
    estatal: Optional[Dict[str, Any]] = None
    mun: Dict[str, Dict[str, Any]] = {}

    for row in rows:
        if len(row) < 4:
            continue
        geo = (row[0] or "").strip()
        nom = (row[1] or "").strip()
        total = _to_float(row[2])
        disponen = _to_float(row[3])
        if total is None:
            continue

        pct = _pct(disponen, total)
        payload = {
            "nom": nom,
            "total": total,
            "disponen": disponen,
            "pct": pct,
        }

        if nom.lower() == "total" and (not geo or geo.lower() == "total"):
            nacional = payload
            continue

        if _GEO_STATE_RE.match(geo):
            if geo == cve_ent:
                estatal = payload
            continue

        m = _GEO_MUN_RE.match(geo)
        if m:
            ent, mun_code = m.group(1), m.group(2)
            if ent != cve_ent:
                continue
            mun[mun_code] = {
                "cve_mun": mun_code,
                "nom_mun": nom,
                **payload,
            }
            continue

    return {
        "nacional": nacional,
        "estatal": estatal,
        "municipios": mun,
        "path": str(path),
        "source": "olap_csv",
    }


def _read_iter_csv_text(zip_path: Path) -> Tuple[str, str]:
    with zipfile.ZipFile(zip_path) as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not members:
            raise ValueError(f"ITER_ZIP_NO_CSV:{zip_path.name}")
        preferred = [n for n in members if "conjunto_de_datos" in n.lower()] or members
        raw = zf.read(preferred[0])
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("latin-1", errors="replace")
    return text, preferred[0]


def _empty_service_bucket() -> Dict[str, Any]:
    return {"nacional": None, "estatal": None, "municipios": {}}


def extract_servicios_from_iter_zips(
    *,
    iter_ent: Path,
    iter_nac: Path,
    cve_ent: str,
) -> Dict[str, Dict[str, Any]]:
    """
    Extrae energía/agua/drenaje a nivel nacional, estatal y municipal.

    Filas ITER:
      - Nacional: ENTIDAD=00 MUN=000 LOC=0000
      - Estatal:  ENTIDAD=cve MUN=000 LOC=0000
      - Mun:      ENTIDAD=cve MUN≠000 LOC=0000
    """
    cve_ent = str(cve_ent).zfill(2)
    out: Dict[str, Dict[str, Any]] = {
        slug: _empty_service_bucket() for slug in SERVICE_SLUGS
    }

    def _apply_row(level: str, row: Dict[str, str], *, mun_code: str = "", nom: str = "") -> None:
        den = None
        for dcol in ITER_DEN_COLS:
            den = _to_float(row.get(dcol))
            if den is not None:
                break
        for slug, ncols in ITER_NUM_COLS.items():
            num = None
            for ncol in ncols:
                num = _to_float(row.get(ncol))
                if num is not None:
                    break
            payload = {
                "nom": nom,
                "total": den,
                "disponen": num,
                "pct": _pct(num, den),
            }
            bucket = out[slug]
            if level == "nacional":
                bucket["nacional"] = payload
            elif level == "estatal":
                bucket["estatal"] = payload
            elif level == "municipio" and mun_code:
                bucket["municipios"][mun_code] = {
                    "cve_mun": mun_code,
                    "nom_mun": nom,
                    **payload,
                }

    # Nacional (ZIP 00)
    nac_text, nac_member = _read_iter_csv_text(iter_nac)
    reader = csv.DictReader(nac_text.splitlines())
    fields = [str(f or "").strip() for f in (reader.fieldnames or [])]
    key_map = {f.casefold(): f for f in fields}

    def col(*names: str) -> Optional[str]:
        for n in names:
            if n.casefold() in key_map:
                return key_map[n.casefold()]
        return None

    # Re-bind with actual header names for both files (headers are stable across ITER)
    k_ent = col("ENTIDAD", "CVE_ENT")
    k_mun = col("MUN", "CVE_MUN", "MUNICIPIO")
    k_loc = col("LOC", "CVE_LOC", "LOCALIDAD")
    k_nom_mun = col("NOM_MUN", "NOM_MUNICIPIO")
    k_nom_ent = col("NOM_ENT", "NOM_ENTIDAD")
    if not k_ent or not k_mun or not k_loc:
        raise ValueError(
            f"ITER_CSV_MISSING_GEO: ent={k_ent} mun={k_mun} loc={k_loc} fields={fields[:25]}"
        )

    def _canon_row(raw: Dict[str, Any]) -> Dict[str, str]:
        mapped: Dict[str, str] = {}
        for k, v in raw.items():
            if k is None:
                continue
            mapped[str(k).strip().upper()] = "" if v is None else str(v)
        return mapped

    def _geo(row: Dict[str, str]) -> Tuple[str, str, str]:
        ent = str(row.get("ENTIDAD") or row.get("CVE_ENT") or "").strip().zfill(2)
        mun = str(row.get("MUN") or row.get("CVE_MUN") or "").strip().zfill(3)
        loc = str(row.get("LOC") or row.get("CVE_LOC") or "").strip().zfill(4)
        return ent, mun, loc

    found_nac = False
    for raw in reader:
        row = _canon_row(raw)
        ent, mun, loc = _geo(row)
        if ent == "00" and mun == "000" and loc == "0000":
            nom = "Total"
            if k_nom_ent:
                nom = str(raw.get(k_nom_ent) or "Total").strip() or "Total"
            _apply_row("nacional", row, nom=nom)
            found_nac = True
            break
    if not found_nac:
        raise ValueError(f"ITER_NAC_ROW_MISSING:{iter_nac.name}:{nac_member}")

    # Entidad + municipios (ZIP entidad activa)
    ent_text, ent_member = _read_iter_csv_text(iter_ent)
    reader_e = csv.DictReader(ent_text.splitlines())
    fields_e = [str(f or "").strip() for f in (reader_e.fieldnames or [])]
    key_map_e = {f.casefold(): f for f in fields_e}

    def col_e(*names: str) -> Optional[str]:
        for n in names:
            if n.casefold() in key_map_e:
                return key_map_e[n.casefold()]
        return None

    k_nom_mun = col_e("NOM_MUN", "NOM_MUNICIPIO") or k_nom_mun
    k_nom_ent = col_e("NOM_ENT", "NOM_ENTIDAD") or k_nom_ent

    found_est = False
    mun_n = 0
    for raw in reader_e:
        row = _canon_row(raw)
        ent, mun, loc = _geo(row)
        if ent != cve_ent or loc != "0000":
            continue
        if mun == "000":
            nom = "Estatal"
            if k_nom_ent:
                nom = str(raw.get(k_nom_ent) or "Estatal").strip() or "Estatal"
            _apply_row("estatal", row, nom=nom)
            found_est = True
            continue
        nom = ""
        if k_nom_mun:
            nom = str(raw.get(k_nom_mun) or "").strip()
        _apply_row("municipio", row, mun_code=mun, nom=nom)
        mun_n += 1

    if not found_est:
        raise ValueError(f"ITER_EST_ROW_MISSING:{iter_ent.name}:{ent_member}:cve={cve_ent}")
    if mun_n < 1:
        raise ValueError(f"ITER_MUN_ROWS_MISSING:{iter_ent.name}:cve={cve_ent}")
    for slug in SERVICE_SLUGS:
        out[slug]["source"] = "iter"
        out[slug]["path_ent"] = str(iter_ent)
        out[slug]["path_nac"] = str(iter_nac)

    return out


def build_molde_rows(
    *,
    energia: Dict[str, Any],
    agua: Dict[str, Any],
    drenaje: Dict[str, Any],
    metric_keys: Optional[Tuple[str, str, str]] = None,
) -> List[Dict[str, Any]]:
    k_e, k_a, k_d = metric_keys or _metric_keys()
    mun_e = energia.get("municipios") or {}
    mun_a = agua.get("municipios") or {}
    mun_d = drenaje.get("municipios") or {}
    codes = sorted(set(mun_e) | set(mun_a) | set(mun_d), key=lambda x: int(x))

    rows: List[Dict[str, Any]] = []
    for code in codes:
        e = mun_e.get(code) or {}
        a = mun_a.get(code) or {}
        d = mun_d.get(code) or {}
        rows.append(
            {
                "cve_mun": code,
                "nom_mun": e.get("nom_mun") or a.get("nom_mun") or d.get("nom_mun") or "",
                k_e: e.get("pct"),
                k_a: a.get("pct"),
                k_d: d.get("pct"),
            }
        )

    nat = {
        "cve_mun": "",
        "nom_mun": "Nacional",
        k_e: (energia.get("nacional") or {}).get("pct"),
        k_a: (agua.get("nacional") or {}).get("pct"),
        k_d: (drenaje.get("nacional") or {}).get("pct"),
    }
    est = {
        "cve_mun": "",
        "nom_mun": "Estatal",
        k_e: (energia.get("estatal") or {}).get("pct"),
        k_a: (agua.get("estatal") or {}).get("pct"),
        k_d: (drenaje.get("estatal") or {}).get("pct"),
    }
    rows.append(nat)
    rows.append(est)
    return rows


def write_molde_xlsx(
    rows: List[Dict[str, Any]],
    *,
    metric_keys: Optional[Tuple[str, str, str]] = None,
) -> bytes:
    from openpyxl import Workbook

    k_e, k_a, k_d = metric_keys or _metric_keys()
    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", k_e, k_a, k_d]
    ws.append(headers)
    for r in rows:
        cve = str(r.get("cve_mun") or "")
        ws.append([cve, r.get("nom_mun") or "", r.get(k_e), r.get(k_a), r.get(k_d)])
    for cell in ws["A"][1:]:
        raw = str(cell.value or "")
        if raw:
            cell.number_format = "@"
            cell.value = raw.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _parse_from_olap_uploads(cve: str, profile: Dict[str, Any]) -> Optional[Dict[str, Dict[str, Any]]]:
    inv = staging_inventory(profile)
    if not inv.get("complete"):
        return None
    paths = expected_service_paths(profile)
    resolved: Dict[str, Path] = {}
    for slug in SERVICE_SLUGS:
        p = paths[slug]
        if p.is_file():
            resolved[slug] = p
            continue
        found = None
        for ext in (".csv", ".txt", ".tsv"):
            cand = p.parent / f"{slug}{ext}"
            if cand.is_file():
                found = cand
                break
        if not found:
            return None
        resolved[slug] = found
    return {
        slug: parse_olap_service_csv(resolved[slug], cve_ent=cve)
        for slug in SERVICE_SLUGS
    }


def package_indicator_servicios_vivh(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = str(terr.get("cve_ent") or profile.get("cve_ent") or "").zfill(2)
    profile["cve_ent"] = cve

    # Preferir ITER automático; si faltan ZIPs, descargar.
    paths = latest_servicios_iter_paths()
    if not paths.get("iter_ent") or not paths.get("iter_nac"):
        dl = download_cpv_servicios_iter_pair(force=bool(force))
        if not dl.get("ok"):
            # Fallback: 3 CSV OLAP en staging
            parsed_fb = _parse_from_olap_uploads(cve, profile)
            if not parsed_fb:
                return {
                    "ok": False,
                    "status": dl.get("status") or "download_failed",
                    "message": dl.get("message")
                    or "No se pudo descargar ITER ni hay CSV OLAP de respaldo.",
                    "download": dl,
                }
            parsed = parsed_fb
            ly = int((profile.get("last_run") or {}).get("year") or 2020)
            source_note = "olap_csv_fallback"
        else:
            paths = latest_servicios_iter_paths()
            ly = int(dl.get("year") or paths.get("year") or 2020)
            parsed = extract_servicios_from_iter_zips(
                iter_ent=paths["iter_ent"],  # type: ignore[arg-type]
                iter_nac=paths["iter_nac"],  # type: ignore[arg-type]
                cve_ent=cve,
            )
            source_note = "iter"
    else:
        ly = int(paths.get("year") or (profile.get("last_download") or {}).get("data_year") or 2020)
        parsed = extract_servicios_from_iter_zips(
            iter_ent=paths["iter_ent"],  # type: ignore[arg-type]
            iter_nac=paths["iter_nac"],  # type: ignore[arg-type]
            cve_ent=cve,
        )
        source_note = "iter"

    edition = str(ly)
    for slug, data in parsed.items():
        if not data.get("nacional"):
            logger.warning("servicios %s: sin fila Nacional", slug)
        if not data.get("estatal"):
            logger.warning("servicios %s: sin fila Estatal cve_ent=%s", slug, cve)
        if not data.get("municipios"):
            return {
                "ok": False,
                "status": "no_municipios",
                "message": (
                    f"Fuente «{slug}» sin municipios de la entidad {cve}."
                ),
            }

    metric_keys = _metric_keys()
    rows = build_molde_rows(
        energia=parsed["energia"],
        agua=parsed["agua"],
        drenaje=parsed["drenaje"],
        metric_keys=metric_keys,
    )
    mun_n = sum(1 for r in rows if str(r.get("cve_mun") or "").strip())
    if mun_n < 1:
        return {
            "ok": False,
            "status": "empty_mold",
            "message": "Molde sin municipios.",
        }

    package_id = f"{PACKAGE_PREFIX}-{edition}"
    pkg_dir = packages_root() / package_id
    mold_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_path = pkg_dir / mold_name
    manifest_path = pkg_dir / "manifest.json"

    if mold_path.is_file() and manifest_path.is_file() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    blob = write_molde_xlsx(rows, metric_keys=metric_keys)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)

    k_e, k_a, k_d = metric_keys
    iter_paths = latest_servicios_iter_paths()
    manifest = {
        "package_id": package_id,
        "kind": "indicator_servicios_vivh",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "data_year": ly,
        "cve_ent": cve,
        "source": source_note,
        "metric_keys": {
            "energia": k_e,
            "agua": k_a,
            "drenaje": k_d,
        },
        "formula": "round(VPH_*/VIVPARH_CV*100, 1)",
        "rows": len(rows),
        "municipios": mun_n,
        "iter_ent": str(iter_paths.get("iter_ent") or ""),
        "iter_nac": str(iter_paths.get("iter_nac") or ""),
        "mold_file": mold_name,
        "note": (
            f"{k_e}/{k_a}/{k_d} desde ITER (equiv. OLAP Viviendas); "
            "filas Nacional + Estatal; entidad = instancia activa."
        ),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    profile = load_profile()
    profile["cve_ent"] = cve
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "rows": len(rows),
        "municipios": mun_n,
        "mold_path": str(mold_path),
        "source": source_note,
    }
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "edition": edition,
        "rows": len(rows),
        "municipios": mun_n,
        "metric_keys": list(metric_keys),
        "source": source_note,
        "message": (
            f"Molde {TEMPLATE_ID}: {mun_n} mun + Nacional/Estatal "
            f"({edition}, {source_note})."
        ),
        "manifest": manifest,
    }
