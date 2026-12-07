"""CE datos abiertos → molde eco_caracteristicas_economicas (CORE-driven columns)."""

from __future__ import annotations

import csv
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_caracteristicas_economicas_fetch import (
    data_year_for_program,
    latest_ce_paths,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_caracteristicas_economicas import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fold(v: Any) -> str:
    s = re.sub(r"\s+", " ", str(v or "").strip()).casefold()
    for a, b in (
        ("á", "a"),
        ("é", "e"),
        ("í", "i"),
        ("ó", "o"),
        ("ú", "u"),
        ("ü", "u"),
        ("ñ", "n"),
    ):
        s = s.replace(a, b)
    return s


def _pad3(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(3)[-3:] if s else ""


def _pad2(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(2)[-2:] if s else ""


def _to_int(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        return int(round(float(str(v).replace(",", "").replace(" ", ""))))
    except (TypeError, ValueError):
        return None


def _to_float2(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return round(float(str(v).replace(",", "").replace(" ", "")), 2)
    except (TypeError, ValueError):
        return None


def metric_keys() -> Tuple[str, ...]:
    """Claves molde desde CORE/Studio; fallback defaults."""
    try:
        from amigo.mold_maps import role_metric_keys

        keys = role_metric_keys(
            TEMPLATE_ID, defaults=DEFAULT_METRIC_KEYS, min_roles=len(DEFAULT_METRIC_KEYS)
        )
        if len(keys) >= len(DEFAULT_METRIC_KEYS):
            return tuple(str(k) for k in keys[: len(DEFAULT_METRIC_KEYS)])
    except Exception as exc:  # noqa: BLE001
        logger.warning("CE metric keys desde CORE falló (%s); defaults", exc)
    return DEFAULT_METRIC_KEYS


def _pick_csv_member(names: Sequence[str]) -> Optional[str]:
    csvs = [n for n in names if n.lower().endswith(".csv")]
    prefer = [
        n
        for n in csvs
        if "conjunto_de_datos" in n.replace("\\", "/").lower()
        and "catalogo" not in n.casefold()
        and "diccionario" not in n.casefold()
        and "/tc_" not in n.replace("\\", "/").lower()
    ]
    if prefer:
        # Prefer tr_ce_* data table
        tr = [n for n in prefer if "/tr_ce_" in n.replace("\\", "/").lower() or n.lower().startswith("tr_ce_")]
        return (tr or prefer)[0]
    return csvs[0] if csvs else None


def _open_zip_csv(zip_path: Path) -> Tuple[str, List[Dict[str, str]], Dict[str, Any]]:
    with zipfile.ZipFile(zip_path) as zf:
        member = _pick_csv_member(zf.namelist())
        if not member:
            raise ValueError(f"CSV_NOT_FOUND:{zip_path.name}")
        raw = zf.read(member)
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    # Detect delimiter
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
        delim = dialect.delimiter
    except Exception:  # noqa: BLE001
        delim = ","
    reader = csv.DictReader(StringIO(text), delimiter=delim)
    rows = [{str(k or "").strip(): (v if v is not None else "") for k, v in row.items()} for row in reader]
    # Normalize header keys upper
    norm_rows: List[Dict[str, str]] = []
    for row in rows:
        norm_rows.append({str(k).strip().upper(): str(v).strip() if v is not None else "" for k, v in row.items()})
    stats = {"member": member, "rows": len(norm_rows), "delimiter": delim}
    return member, norm_rows, stats


def _row_matches_filters(
    row: Dict[str, str],
    *,
    codigo_total: str,
) -> bool:
    codigo = _fold(row.get("CODIGO"))
    want = _fold(codigo_total)
    if codigo != want:
        return False
    # id_estrato vacío = suma de estratos
    estrato = str(row.get("ID_ESTRATO") or "").strip()
    return estrato == ""


def extract_from_entity_csv(
    zip_path: Path,
    *,
    cve_ent: str,
    codigo_total: str = "TOTAL DE SECTOR",
    field_ue: str = "UE",
    field_pers: str = "H001A",
    field_prod: str = "A111A",
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], Dict[str, Any]]:
    """Municipios + fila estatal (E04 vacío)."""
    member, rows, base_stats = _open_zip_csv(zip_path)
    home = cve_ent.zfill(2)
    mun_rows: List[Dict[str, Any]] = []
    estatal: Optional[Dict[str, Any]] = None
    kept = 0
    for row in rows:
        if not _row_matches_filters(row, codigo_total=codigo_total):
            continue
        ent = _pad2(row.get("E03"))
        if ent and ent != home:
            continue
        kept += 1
        vals = {
            "ue": _to_int(row.get(field_ue.upper()) or row.get(field_ue)),
            "pers_ocup": _to_int(row.get(field_pers.upper()) or row.get(field_pers)),
            "prod_brut": _to_float2(row.get(field_prod.upper()) or row.get(field_prod)),
        }
        mun = str(row.get("E04") or "").strip()
        if not mun:
            estatal = {"cve_mun": "", "nom_mun": "Estatal", **vals}
            continue
        cve_mun = _pad3(mun)
        if not cve_mun or cve_mun == "000":
            continue
        mun_rows.append({"cve_mun": cve_mun, "nom_mun": "", **vals})

    mun_rows.sort(key=lambda r: int(r["cve_mun"]))
    stats = {
        **base_stats,
        "filtered": kept,
        "municipalities": len(mun_rows),
        "estatal_ue": (estatal or {}).get("ue"),
        "member": member,
        "cve_ent": home,
    }
    return mun_rows, estatal, stats


def extract_nacional_csv(
    zip_path: Path,
    *,
    codigo_total: str = "TOTAL DE SECTOR",
    field_ue: str = "UE",
    field_pers: str = "H001A",
    field_prod: str = "A111A",
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    member, rows, base_stats = _open_zip_csv(zip_path)
    hits = [r for r in rows if _row_matches_filters(r, codigo_total=codigo_total)]
    # Prefer empty E03/E04 national aggregate
    pick = None
    for r in hits:
        if not str(r.get("E03") or "").strip() and not str(r.get("E04") or "").strip():
            pick = r
            break
    if pick is None and hits:
        pick = hits[0]
    if not pick:
        return None, {**base_stats, "filtered": 0, "member": member}
    vals = {
        "cve_mun": "",
        "nom_mun": "Nacional",
        "ue": _to_int(pick.get(field_ue.upper()) or pick.get(field_ue)),
        "pers_ocup": _to_int(pick.get(field_pers.upper()) or pick.get(field_pers)),
        "prod_brut": _to_float2(pick.get(field_prod.upper()) or pick.get(field_prod)),
    }
    stats = {
        **base_stats,
        "filtered": len(hits),
        "nacional_ue": vals.get("ue"),
        "member": member,
    }
    return vals, stats


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
    """Skeleton CORE usa claves ``cve``/``nom`` (no cve_mun/nom_mun)."""
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import municipal_skeleton_rows

        rows, _special = municipal_skeleton_rows(cve_ent)
        for r in rows:
            mun = _pad3(r.get("cve") or r.get("cve_mun"))
            nom = str(r.get("nom") or r.get("nom_mun") or r.get("nomgeo") or "").strip()
            if mun:
                out[mun] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("skeleton municipal CE: %s", exc)
    return out


def _assign_metrics(
    row: Dict[str, Any],
    *,
    logical: Dict[str, Any],
    keys: Sequence[str],
) -> None:
    """Por nombre si coincide; si Studio renombra, cae a posición de rol."""
    for i, k in enumerate(keys):
        if k in logical:
            row[k] = logical[k]
            continue
        src_key = DEFAULT_METRIC_KEYS[i] if i < len(DEFAULT_METRIC_KEYS) else k
        row[k] = logical.get(src_key)


def build_mold_rows(
    mun_rows: List[Dict[str, Any]],
    *,
    cve_ent: str,
    estatal: Optional[Dict[str, Any]],
    nacional: Optional[Dict[str, Any]],
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    by_mun = {str(r["cve_mun"]).zfill(3): r for r in mun_rows}
    mun_keys = set(names.keys()) | set(by_mun.keys())
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row: Dict[str, Any] = {
            "cve_mun": mun,
            "nom_mun": names.get(mun) or src.get("nom_mun") or "",
        }
        logical = {
            "ue": src.get("ue"),
            "pers_ocup": src.get("pers_ocup"),
            "prod_brut": src.get("prod_brut"),
        }
        _assign_metrics(row, logical=logical, keys=keys)
        rows.append(row)

    def _special(label: str, src: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"cve_mun": "", "nom_mun": label}
        logical = {
            "ue": (src or {}).get("ue"),
            "pers_ocup": (src or {}).get("pers_ocup"),
            "prod_brut": (src or {}).get("prod_brut"),
        }
        _assign_metrics(out, logical=logical, keys=keys)
        return out

    rows.append(_special("Nacional", nacional))
    rows.append(_special("Estatal", estatal))
    return rows


def write_molde_xlsx(rows: List[Dict[str, Any]], *, keys: Sequence[str]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", *keys]
    ws.append(list(headers))
    for r in rows:
        ws.append([str(r.get("cve_mun") or ""), r.get("nom_mun") or "", *[r.get(k) for k in keys]])
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_caracteristicas_economicas(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile)
    paths = latest_ce_paths()
    ent_path = paths.get("entidad")
    nac_path = paths.get("nacional")
    if not ent_path or not nac_path:
        return {
            "ok": False,
            "status": "inputs_missing",
            "message": "Faltan ZIP CE entidad o nacional en staging (ejecute descarga).",
            "paths": {k: str(v) if v else None for k, v in paths.items()},
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    program_year = int(ld.get("program_year") or ld.get("year") or 0)
    data_year = int(ld.get("data_year") or 0)
    if program_year < 1999:
        m = re.search(r"_ce_(?:nac|[a-z]+)_(\d{4})_", ent_path.name, re.I)
        if not m:
            m = re.search(r"(\d{4})", ent_path.name)
        program_year = int(m.group(1)) if m else 0
    if data_year < 1990:
        data_year = data_year_for_program(program_year) if program_year >= 1999 else 0
    if program_year < 1999 or data_year < 1990:
        return {
            "ok": False,
            "status": "year_missing",
            "message": "No se pudo resolver año CE / data_year.",
        }

    keys = metric_keys()
    package_id = f"{PACKAGE_PREFIX}-{program_year}"[:80]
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

    codigo = str(profile.get("ce_codigo_total") or "TOTAL DE SECTOR")
    field_ue = str(profile.get("ce_field_ue") or "UE")
    field_pers = str(profile.get("ce_field_pers_ocup") or "H001A")
    field_prod = str(profile.get("ce_field_prod_brut") or "A111A")

    mun_raw, estatal, ent_stats = extract_from_entity_csv(
        ent_path,
        cve_ent=cve,
        codigo_total=codigo,
        field_ue=field_ue,
        field_pers=field_pers,
        field_prod=field_prod,
    )
    if not mun_raw:
        return {
            "ok": False,
            "status": "municipal_empty",
            "message": "CE entidad sin municipios (CODIGO=TOTAL DE SECTOR, ID_ESTRATO vacío).",
            "stats": ent_stats,
        }
    nacional, nac_stats = extract_nacional_csv(
        nac_path,
        codigo_total=codigo,
        field_ue=field_ue,
        field_pers=field_pers,
        field_prod=field_prod,
    )
    if not nacional:
        return {
            "ok": False,
            "status": "nacional_empty",
            "message": "CE nacional sin fila TOTAL DE SECTOR / estrato vacío.",
            "stats": nac_stats,
        }

    rows = build_mold_rows(
        mun_raw, cve_ent=cve, estatal=estatal, nacional=nacional, keys=keys
    )
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))

    manifest = {
        "package_id": package_id,
        "kind": "indicator_caracteristicas_economicas",
        "template_id": TEMPLATE_ID,
        "edition": f"{program_year}|{data_year}",
        "program_year": program_year,
        "data_year": data_year,
        "upc": f"{program_year}|{data_year}",
        "periodo": str(data_year),
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "metric_keys": list(keys),
        "rows_municipal": len([r for r in rows if str(r.get("cve_mun") or "").isdigit()]),
        "mold_file": mold_name,
        "entidad_path": str(ent_path),
        "nacional_path": str(nac_path),
        "ent_stats": ent_stats,
        "nac_stats": nac_stats,
        "nacional_ue": nacional.get("ue"),
        "estatal_ue": (estatal or {}).get("ue"),
        "note": (
            f"CE {program_year} (datos {data_year}): CODIGO=TOTAL DE SECTOR, "
            f"ID_ESTRATO vacío; UE/H001A/A111A → {list(keys)}; E04 vacío=Estatal."
        ),
        "packaged_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    result = {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "template_id": TEMPLATE_ID,
        "edition": manifest["edition"],
        "program_year": program_year,
        "data_year": data_year,
        "cve_ent": cve,
        "rows_municipal": manifest["rows_municipal"],
        "metric_keys": list(keys),
        "mold_path": str(mold_path),
        "message": (
            f"Paquete {package_id}: {manifest['rows_municipal']} mun + Nacional/Estatal "
            f"(keys={list(keys)})."
        ),
    }
    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": manifest["edition"],
        "periodo": str(data_year),
        "program_year": program_year,
        "data_year": data_year,
        "rows_municipal": manifest["rows_municipal"],
        "metric_keys": list(keys),
        "mold_path": str(mold_path),
    }
    save_profile(profile)
    return result
