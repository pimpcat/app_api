"""ZIP Recursos humanos → molde gov_habitantes_por_policia."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_habitantes_por_policia_fetch import (
    discover_conjunto,
    ensure_population_file,
    latest_habpol_zip_path,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_habitantes_por_policia import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_CSV_NAME = re.compile(r"m3s1p22_cngmd\d{4}\.csv$", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digits(value: Any) -> str:
    s = str(value or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    return "".join(ch for ch in s if ch.isdigit())


def _ent_code(value: Any) -> str:
    digits = _digits(value)
    if not digits:
        return ""
    return digits.zfill(2)[-2:]


def _mun_code(value: Any) -> str:
    digits = _digits(value)
    if not digits:
        return ""
    return digits.zfill(3)[-3:]


def _from_cvegeo(value: Any) -> Tuple[str, str]:
    digits = _digits(value)
    if len(digits) >= 5:
        return _ent_code(digits[:-3]), digits[-3:]
    if len(digits) == 4:
        return digits[:1].zfill(2), digits[-3:]
    return "", ""


def _number(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip().replace(",", "").replace(" ", "")
    if not s or s in {"-", "NA", "N/D", "ND"}:
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _ratio(pob: Optional[int], pol: int) -> Optional[int]:
    if pob is None:
        return None
    if pol <= 0:
        return int(pob)
    return int(round(float(pob) / float(pol)))


def _skeleton(cve_ent: str) -> Dict[str, str]:
    from data_refresh.template_columns import municipal_skeleton_rows

    rows, _special = municipal_skeleton_rows(cve_ent)
    out: Dict[str, str] = {}
    for r in rows:
        mun = _mun_code(r.get("cve") or r.get("cve_mun"))
        nom = str(r.get("nom") or r.get("nom_mun") or r.get("nomgeo") or "").strip()
        if mun and mun != "000" and nom:
            out[mun] = nom
    return out


def _metric_keys() -> Tuple[str, ...]:
    try:
        from amigo.mold_maps import role_metric_keys

        keys = role_metric_keys(
            TEMPLATE_ID,
            defaults=DEFAULT_METRIC_KEYS,
            min_roles=len(DEFAULT_METRIC_KEYS),
        )
        if len(keys) >= len(DEFAULT_METRIC_KEYS):
            return tuple(str(k) for k in keys[: len(DEFAULT_METRIC_KEYS)])
    except Exception as exc:  # noqa: BLE001
        logger.warning("métricas habitantes por policía desde CORE: %s", exc)
    return DEFAULT_METRIC_KEYS


def _csv_member(zf: zipfile.ZipFile) -> str:
    hits = [
        name
        for name in zf.namelist()
        if _CSV_NAME.search(name.replace("\\", "/").split("/")[-1])
        and "diccionario" not in name.casefold()
    ]
    if not hits:
        raise ValueError("CSV_M3S1P22_MISSING")
    hits.sort(key=lambda name: zf.getinfo(name).file_size, reverse=True)
    return hits[0]


def _read_csv_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _rows_from_csv(text: str) -> List[Dict[str, str]]:
    sample = text[:4000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ValueError("CSV_HEADER_MISSING")
    out: List[Dict[str, str]] = []
    for row in reader:
        folded = {
            str(k or "").strip().casefold(): ("" if v is None else str(v).strip())
            for k, v in row.items()
        }
        out.append(folded)
    return out


def sum_policias(path: Path, *, cve_ent: str) -> Tuple[Dict[str, int], Dict[str, Any]]:
    home = str(cve_ent).zfill(2)[-2:]
    sums: Dict[str, float] = {}
    file_muns = set()
    with zipfile.ZipFile(path) as zf:
        member = _csv_member(zf)
        rows = _rows_from_csv(_read_csv_text(zf.read(member)))
    if not rows or "sexostt" not in rows[0]:
        raise ValueError("SEXOSTT_MISSING")
    for row in rows:
        ent = _ent_code(row.get("cve_ent"))
        mun = _mun_code(row.get("cve_mun"))
        if not ent or not mun:
            ent_g, mun_g = _from_cvegeo(row.get("cvegeo"))
            ent = ent or ent_g
            mun = mun or mun_g
        if ent != home or not mun or mun == "000":
            continue
        file_muns.add(mun)
        sums[mun] = sums.get(mun, 0.0) + _number(row.get("sexostt"))
    pol = {mun: int(round(total)) for mun, total in sums.items()}
    stats = {
        "csv_member": member,
        "file_municipalities": len(file_muns),
        "police_total": int(sum(pol.values())),
        "zero_in_file": sum(1 for v in pol.values() if v <= 0),
    }
    return pol, stats


def _population_map(path: Path, profile: Dict[str, Any]) -> Tuple[Dict[str, int], int]:
    from inegi_watcher.indicator_poblacion_adapt import extract_municipal_poblacion

    parsed = extract_municipal_poblacion(path, profile)
    out: Dict[str, int] = {}
    for mun, row in parsed.items():
        code = _mun_code(mun)
        pob = row.get("pob_tot")
        if code and isinstance(pob, int):
            out[code] = pob
    if not out:
        raise ValueError(f"POB_EMPTY:{path.name}")
    return out, len(out)


def parse_habitantes(
    zip_path: Path,
    pop_path: Path,
    *,
    cve_ent: str,
    pop_profile: Dict[str, Any],
) -> Tuple[Dict[str, Dict[str, Optional[int]]], Dict[str, Any]]:
    home = str(cve_ent).zfill(2)[-2:]
    skeleton = _skeleton(home)
    if not skeleton:
        raise ValueError(f"CORE_MUN_MISSING:{home}")
    pol, pol_stats = sum_policias(zip_path, cve_ent=home)
    pob, pob_count = _population_map(pop_path, pop_profile)
    by_mun: Dict[str, Dict[str, Optional[int]]] = {}
    missing_pob = []
    zero_pol = 0
    for mun in skeleton:
        police = int(pol.get(mun) or 0)
        population = pob.get(mun)
        if population is None:
            missing_pob.append(mun)
        if police <= 0:
            zero_pol += 1
        by_mun[mun] = {
            "pob_tot": population,
            "pol_prev": police,
            "habxpol": _ratio(population, police),
        }
    unmatched = sorted(m for m in pol if m not in skeleton)
    filled = sum(1 for v in by_mun.values() if (v.get("pol_prev") or 0) > 0)
    stats = {
        "ok": True,
        "cve_ent": home,
        "municipalities": len(by_mun),
        "municipal_with_police": filled,
        "zero_police": zero_pol,
        "missing_population": missing_pob[:30],
        "missing_population_count": len(missing_pob),
        "population_municipalities": pob_count,
        "unmatched": unmatched[:30],
        "unmatched_count": len(unmatched),
        **pol_stats,
    }
    return by_mun, stats


def build_mold_rows(
    by_mun: Dict[str, Dict[str, Optional[int]]],
    *,
    cve_ent: str,
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _skeleton(cve_ent)
    rows: List[Dict[str, Any]] = []
    for mun in sorted(names, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row: Dict[str, Any] = {"cve_mun": mun, "nom_mun": names.get(mun) or ""}
        for i, key in enumerate(keys):
            if key in src:
                row[key] = src.get(key)
            else:
                src_key = DEFAULT_METRIC_KEYS[i] if i < len(DEFAULT_METRIC_KEYS) else key
                row[key] = src.get(src_key)
        rows.append(row)
    return rows


def write_molde_xlsx(rows: List[Dict[str, Any]], *, keys: Sequence[str]) -> bytes:
    from io import BytesIO

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", *keys])
    for r in rows:
        ws.append([str(r.get("cve_mun") or ""), r.get("nom_mun") or "", *[r.get(k) for k in keys]])
    for cell in ws["A"][1:]:
        val = str(cell.value or "").strip()
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
        else:
            cell.value = val
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_habitantes_por_policia(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    zip_path = latest_habpol_zip_path(profile)
    if not zip_path or not zip_path.is_file():
        return {
            "ok": False,
            "status": "zip_missing",
            "message": "Sin Recursos humanos en staging. Ejecute Descargar primero.",
        }

    info = discover_conjunto(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    program_year = str(
        (info.get("program_year") if info.get("ok") else None) or last_dl.get("program_year") or ""
    )
    data_year = str(
        (info.get("data_year") if info.get("ok") else None) or last_dl.get("edition") or ""
    )
    pop = ensure_population_file(profile, force=False)
    if not pop.get("ok") or not pop.get("path"):
        return {
            "ok": False,
            "status": pop.get("status") or "population_missing",
            "message": pop.get("message") or "No se pudo leer la población del censo latest.",
        }
    pop_path = Path(str(pop["path"]))
    from inegi_watcher.indicator_habitantes_por_policia_fetch import _population_profile

    try:
        by_mun, stats = parse_habitantes(
            zip_path,
            pop_path,
            cve_ent=cve,
            pop_profile=_population_profile(profile, cve),
        )
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}

    census_year = str(pop.get("census_year") or "")
    package_id = f"{PACKAGE_PREFIX}-{program_year or data_year}"[:80]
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

    keys = _metric_keys()
    rows = build_mold_rows(by_mun, cve_ent=cve, keys=keys)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))
    manifest = {
        "package_id": package_id,
        "kind": "indicator_habitantes_por_policia",
        "template_id": TEMPLATE_ID,
        "edition": data_year,
        "periodo": data_year,
        "program_year": program_year,
        "folder_year": program_year,
        "census_year": census_year,
        "upc": (info.get("upc") if info.get("ok") else None) or f"cngmd_{program_year}_rec_huma_sp",
        "cve_ent": cve,
        "mold_file": mold_name,
        "rows": len(rows),
        "municipal_with_police": stats.get("municipal_with_police"),
        "zero_police": stats.get("zero_police"),
        "police_total": stats.get("police_total"),
        "unmatched_count": stats.get("unmatched_count"),
        "unmatched": stats.get("unmatched"),
        "built_at": _utc_now_iso(),
        "source_url": info.get("url") if info.get("ok") else last_dl.get("url"),
        "population_path": str(pop_path),
        "title": info.get("title") if info.get("ok") else "Seguridad pública|Recursos humanos",
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "package_id": package_id,
        "periodo": data_year,
        "program_year": program_year,
        "census_year": census_year,
        "cve_ent": cve,
        "mold_path": str(mold_path),
        "stats": stats,
    }
    save_profile(profile)
    note = ""
    if stats.get("unmatched_count"):
        note = f" Sin clave CORE: {stats['unmatched_count']} municipio(s)."
    if stats.get("zero_police"):
        note += f" Sin policías: {stats['zero_police']} (habitantes por policía = población)."
    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "message": (
            f"Molde {package_id}: {stats.get('municipalities')} municipios, "
            f"{stats.get('municipal_with_police')} con policía, "
            f"población CPV {census_year}, dato {data_year}.{note}"
        ),
        "stats": stats,
        "census_year": census_year,
        "periodo": data_year,
    }
