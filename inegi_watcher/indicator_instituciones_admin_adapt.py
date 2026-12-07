"""CNGMD hojas 1 y 4 → molde gov_instituciones_admin_publica.

Hoja 1: total / centralizada / paraestatal.
Hoja 4: personal (columna Total).
CVE_GEO 00000 = nacional. CVE_MUN 000 de la entidad activa = estatal.
El resto de CVE_MUN de esa entidad llena el molde. Las claves de CORE
dan el esqueleto; la entidad sale de require_territory.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_instituciones_admin_fetch import (
    discover_tabulado,
    latest_inst_xlsx_path,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_instituciones_admin import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_YEAR_RE = re.compile(r"^(20\d{2})$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fold(v: Any) -> str:
    s = re.sub(r"\s+", " ", str(v or "").replace("\n", " ").strip()).casefold()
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
    return s.strip()


def _code(v: Any, width: int) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return ""
    if isinstance(v, float) and v == int(v):
        v = int(v)
    if isinstance(v, int):
        return str(v).zfill(width)[-width:]
    s = str(v).strip()
    if re.fullmatch(r"\d+\.0+", s):
        s = str(int(float(s)))
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    return digits.zfill(width)[-width:]


def _to_float2(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    raw = str(v).replace("\u00a0", " ").strip().replace(",", "").replace(" ", "")
    if not raw or raw.casefold() in {"*", "n.d.", "nd", "na", "ns", "-", "nd."}:
        return None
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return None


def _load_book(path: Path):
    raw = path.read_bytes()
    if raw[:2] != b"PK":
        raise ValueError(f"XLSX_REQUIRED:{path.name}")
    from openpyxl import load_workbook

    return load_workbook(BytesIO(raw), read_only=True, data_only=True)


def _sheet(wb, name: str):
    for sheet_name in wb.sheetnames:
        if str(sheet_name).strip() == name:
            return wb[sheet_name]
    raise ValueError(f"SHEET_MISSING:{name}")


def _rows(ws) -> List[List[Any]]:
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _header(rows: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    for i, row in enumerate(rows[:20]):
        folded = [_fold(c) for c in row]
        if "cve_ent" in folded and "cve_mun" in folded and "cve_geo" in folded:
            roles: Dict[str, int] = {}
            for col, label in enumerate(folded):
                if not label or label in roles.values():
                    continue
                if label == "cve_geo" and "geo" not in roles:
                    roles["geo"] = col
                elif label == "cve_ent" and "ent" not in roles:
                    roles["ent"] = col
                elif label == "cve_mun" and "mun" not in roles:
                    roles["mun"] = col
                elif label.startswith("municipio") and "nom" not in roles:
                    roles["nom"] = col
                elif label == "total" and "total" not in roles:
                    roles["total"] = col
                elif label.startswith("centraliz") and "central" not in roles:
                    roles["central"] = col
                elif label.startswith("paraestat") and "para" not in roles:
                    roles["para"] = col
            return i, roles
    return -1, {}


def _cell(row: Sequence[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _year_in_banner(rows: List[List[Any]]) -> str:
    for row in rows[:8]:
        for cell in row[:6]:
            text = str(cell or "").strip()
            if _YEAR_RE.match(text):
                return text
    return ""


def _read_sheet(
    rows: List[List[Any]], *, home: str, want_para: bool
) -> Tuple[Dict[str, Dict[str, Optional[float]]], Dict[str, Optional[float]], Dict[str, Optional[float]], Dict[str, Any]]:
    hdr, roles = _header(rows)
    needed = ["geo", "ent", "mun", "total"]
    if want_para:
        needed += ["central", "para"]
    missing = [k for k in needed if k not in roles]
    if hdr < 0 or missing:
        raise ValueError("INST_HEADERS_MISSING:" + ",".join(missing or ["header"]))

    by_mun: Dict[str, Dict[str, Optional[float]]] = {}
    nacional: Dict[str, Optional[float]] = {}
    estatal: Dict[str, Optional[float]] = {}
    extra: List[str] = []

    def pack(row: Sequence[Any]) -> Dict[str, Optional[float]]:
        out = {"total": _to_float2(_cell(row, roles.get("total")))}
        if want_para:
            out["central"] = _to_float2(_cell(row, roles.get("central")))
            out["para"] = _to_float2(_cell(row, roles.get("para")))
        return out

    for row in rows[hdr + 1 :]:
        geo = _code(_cell(row, roles.get("geo")), 5)
        ent = _code(_cell(row, roles.get("ent")), 2)
        mun = _code(_cell(row, roles.get("mun")), 3)
        if not geo and not ent:
            continue
        if geo == "00000" or (ent == "00" and mun == "000"):
            if not nacional:
                nacional = pack(row)
            continue
        if ent != home:
            continue
        if mun == "000":
            estatal = pack(row)
            continue
        if not mun:
            continue
        by_mun[mun] = pack(row)

    return by_mun, nacional, estatal, {"roles": roles, "unmatched_preview": extra}


def _skeleton(cve_ent: str) -> Dict[str, str]:
    from data_refresh.template_columns import municipal_skeleton_rows

    rows, _special = municipal_skeleton_rows(cve_ent)
    out: Dict[str, str] = {}
    for r in rows:
        mun = _code(r.get("cve") or r.get("cve_mun"), 3)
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
        logger.warning("métricas instituciones admin desde CORE: %s", exc)
    return DEFAULT_METRIC_KEYS


def parse_est_org_rec(
    path: Path, *, cve_ent: str
) -> Tuple[Dict[str, Dict[str, Optional[float]]], Dict[str, Optional[float]], Dict[str, Optional[float]], Dict[str, Any]]:
    home = str(cve_ent).zfill(2)[-2:]
    skeleton = _skeleton(home)
    if not skeleton:
        raise ValueError(f"CORE_MUN_MISSING:{home}")

    wb = _load_book(path)
    try:
        rows1 = _rows(_sheet(wb, "1"))
        rows4 = _rows(_sheet(wb, "4"))
    finally:
        wb.close()

    inst_mun, inst_nac, inst_est, _meta1 = _read_sheet(rows1, home=home, want_para=True)
    per_mun, per_nac, per_est, _meta4 = _read_sheet(rows4, home=home, want_para=False)
    data_year = _year_in_banner(rows1) or _year_in_banner(rows4)

    by_mun: Dict[str, Dict[str, Optional[float]]] = {}
    file_muns = set(inst_mun) | set(per_mun)
    for mun in skeleton:
        inst = inst_mun.get(mun) or {}
        per = per_mun.get(mun) or {}
        by_mun[mun] = {
            "total_inst": inst.get("total"),
            "inst_central": inst.get("central"),
            "inst_parampal": inst.get("para"),
            "personal": per.get("total"),
        }
    unmatched = sorted(m for m in file_muns if m not in skeleton)

    def special(inst: Dict[str, Optional[float]], per: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
        return {
            "total_inst": inst.get("total"),
            "inst_central": inst.get("central"),
            "inst_parampal": inst.get("para"),
            "personal": per.get("total"),
        }

    filled = sum(
        1
        for v in by_mun.values()
        if any(v.get(k) not in (None, 0, 0.0) for k in DEFAULT_METRIC_KEYS)
    )
    stats = {
        "ok": True,
        "cve_ent": home,
        "municipalities": len(by_mun),
        "municipal_with_values": filled,
        "file_municipalities": len(file_muns),
        "unmatched": unmatched[:30],
        "unmatched_count": len(unmatched),
        "data_year_sheet": data_year,
        "has_nacional": bool(inst_nac or per_nac),
        "has_estatal": bool(inst_est or per_est),
    }
    return by_mun, special(inst_nac, per_nac), special(inst_est, per_est), stats


def _assign(row: Dict[str, Any], logical: Dict[str, Any], keys: Sequence[str]) -> None:
    for i, k in enumerate(keys):
        if k in logical:
            row[k] = logical[k]
            continue
        src = DEFAULT_METRIC_KEYS[i] if i < len(DEFAULT_METRIC_KEYS) else k
        row[k] = logical.get(src)


def build_mold_rows(
    by_mun: Dict[str, Dict[str, Optional[float]]],
    *,
    cve_ent: str,
    nacional: Dict[str, Optional[float]],
    estatal: Dict[str, Optional[float]],
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _skeleton(cve_ent)
    rows: List[Dict[str, Any]] = []
    for mun in sorted(names, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row: Dict[str, Any] = {"cve_mun": mun, "nom_mun": names.get(mun) or ""}
        logical = {k: src.get(k) for k in DEFAULT_METRIC_KEYS}
        _assign(row, logical, keys)
        rows.append(row)

    def special(label: str, src: Dict[str, Optional[float]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"cve_mun": "", "nom_mun": label}
        logical = {k: src.get(k) for k in DEFAULT_METRIC_KEYS}
        _assign(out, logical, keys)
        return out

    rows.append(special("Nacional", nacional))
    rows.append(special("Estatal", estatal))
    return rows


def write_molde_xlsx(rows: List[Dict[str, Any]], *, keys: Sequence[str]) -> bytes:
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


def package_indicator_instituciones_admin(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    xlsx_path = latest_inst_xlsx_path(profile)
    if not xlsx_path or not xlsx_path.is_file():
        return {
            "ok": False,
            "status": "xlsx_missing",
            "message": "Sin tabulado en staging. Ejecute Descargar primero.",
        }

    info = discover_tabulado(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    program_year = str(
        (info.get("program_year") if info.get("ok") else None)
        or last_dl.get("program_year")
        or ""
    )
    try:
        by_mun, nacional, estatal, stats = parse_est_org_rec(xlsx_path, cve_ent=cve)
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}

    data_year = str(stats.get("data_year_sheet") or (info.get("data_year") if info.get("ok") else "") or last_dl.get("edition") or "")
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
    rows = build_mold_rows(
        by_mun, cve_ent=cve, nacional=nacional, estatal=estatal, keys=keys
    )
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))
    manifest = {
        "package_id": package_id,
        "kind": "indicator_instituciones_admin",
        "template_id": TEMPLATE_ID,
        "edition": data_year,
        "periodo": data_year,
        "program_year": program_year,
        "folder_year": program_year,
        "upc": (info.get("upc") if info.get("ok") else None) or f"cngmd_{program_year}_est_org_rec",
        "cve_ent": cve,
        "mold_file": mold_name,
        "rows": len(rows),
        "municipal_with_values": stats.get("municipal_with_values"),
        "unmatched_count": stats.get("unmatched_count"),
        "unmatched": stats.get("unmatched"),
        "built_at": _utc_now_iso(),
        "source_url": info.get("url") if info.get("ok") else last_dl.get("url"),
        "title": info.get("title") if info.get("ok") else "Estructura organizacional y recursos",
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "package_id": package_id,
        "periodo": data_year,
        "program_year": program_year,
        "cve_ent": cve,
        "mold_path": str(mold_path),
        "stats": stats,
    }
    save_profile(profile)
    note = ""
    if stats.get("unmatched_count"):
        note = f" Sin clave CORE: {stats['unmatched_count']} municipio(s)."
    if not stats.get("has_estatal"):
        note += " No hubo fila estatal (CVE_MUN 000)."
    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "message": (
            f"Molde {mold_name} · CNGMD {program_year} · dato {data_year} · "
            f"cve_ent={cve} · {stats.get('municipal_with_values')} municipios con dato.{note}"
        ),
        "stats": stats,
    }
