"""Cuadro 24.10 → molde gov_inversion_publica (nombres → cve CORE de la entidad activa)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_inversion_publica_fetch import (
    discover_cuadro_24_10,
    latest_inv_xls_path,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_inversion_publica import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_SKIP_NAME = re.compile(
    r"^(estado|entidad|entidad federativa|no especificado|total|nacional|"
    r"nota|fuente|a/|cuadro)\b"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fold(v: Any) -> str:
    raw = str(v or "")
    raw = re.sub(r"([A-Za-zÁÉÍÓÚÜÑáéíóúüñ])-\s*([A-Za-zÁÉÍÓÚÜÑáéíóúüñ])", r"\1\2", raw)
    s = re.sub(r"\s+", " ", raw.strip()).casefold()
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
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _pad3(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(3)[-3:] if s else ""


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


def _load_rows(path: Path) -> List[List[Any]]:
    raw = path.read_bytes()
    if raw[:2] == b"PK":
        from openpyxl import load_workbook

        wb = load_workbook(BytesIO(raw), read_only=True, data_only=True)
        try:
            ws = wb[wb.sheetnames[0]]
            return [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    import xlrd

    book = xlrd.open_workbook(file_contents=raw)
    sh = book.sheet_by_index(0)
    return [sh.row_values(i) for i in range(sh.nrows)]


def _find_header(rows: List[List[Any]]) -> int:
    for i, row in enumerate(rows[:25]):
        shorts = [_fold(c) for c in row if _fold(c) and len(_fold(c)) <= 40]
        if "municipio" in shorts and "total" in shorts:
            return i
    return -1


def _roles(headers: Sequence[Any]) -> Dict[str, int]:
    folded = [_fold(h) for h in headers]
    out: Dict[str, int] = {}

    def take(role: str, pred) -> None:
        if role in out:
            return
        for i, label in enumerate(folded):
            if label and pred(label):
                out[role] = i
                return

    take("nom", lambda f: f == "municipio" or f.startswith("municipio"))
    take("total_inv", lambda f: f == "total")
    take("gob_inv", lambda f: f == "gobierno")
    take("desoc_inv", lambda f: "desarrollo social" in f)
    take("desec_inv", lambda f: "desarrollo economico" in f)
    take("otras_inv", lambda f: f == "otras" or f.startswith("otras"))
    return out


def _cell(row: Sequence[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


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
        logger.warning("métricas inversión pública desde CORE: %s", exc)
    return DEFAULT_METRIC_KEYS


def _skeleton(cve_ent: str) -> Dict[str, str]:
    """cve_mun → nombre oficial CORE de la entidad activa."""
    from data_refresh.template_columns import municipal_skeleton_rows

    rows, _special = municipal_skeleton_rows(cve_ent)
    out: Dict[str, str] = {}
    for r in rows:
        mun = _pad3(r.get("cve") or r.get("cve_mun"))
        nom = str(r.get("nom") or r.get("nom_mun") or r.get("nomgeo") or "").strip()
        if mun and nom:
            out[mun] = nom
    return out


def parse_cuadro_24_10(
    path: Path, *, cve_ent: str
) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Optional[float]], Dict[str, Any]]:
    home = str(cve_ent).zfill(2)[-2:]
    rows = _load_rows(path)
    hdr = _find_header(rows)
    if hdr < 0:
        raise ValueError(f"INV_HEADERS_MISSING:{path.name}")
    roles = _roles(rows[hdr])
    needed = ("nom", "total_inv", "gob_inv", "desoc_inv", "desec_inv")
    missing = [k for k in needed if k not in roles]
    if missing:
        raise ValueError(f"INV_HEADERS_MISSING:{path.name}:{','.join(missing)}")

    skeleton = _skeleton(home)
    if not skeleton:
        raise ValueError(f"CORE_MUN_MISSING:{home}")
    by_name = {_fold(nom): cve for cve, nom in skeleton.items()}

    by_mun: Dict[str, Dict[str, float]] = {
        cve: {k: 0.0 for k in DEFAULT_METRIC_KEYS} for cve in skeleton
    }
    estatal: Dict[str, Optional[float]] = {k: None for k in DEFAULT_METRIC_KEYS}
    unmatched: List[str] = []
    matched = 0
    metric_roles = ("total_inv", "gob_inv", "desoc_inv", "desec_inv", "otras_inv")

    for row in rows[hdr + 1 :]:
        if not row:
            continue
        nom = str(_cell(row, roles.get("nom")) or "").strip()
        if not nom:
            continue
        key = _fold(nom)
        if not key or _SKIP_NAME.match(key):
            if key == "estado" or key.startswith("entidad"):
                for role in metric_roles:
                    estatal[role] = _to_float2(_cell(row, roles.get(role)))
            continue
        vals = {role: _to_float2(_cell(row, roles.get(role))) for role in metric_roles}
        if all(v is None for v in vals.values()):
            continue
        cve = by_name.get(key)
        if not cve:
            unmatched.append(nom)
            continue
        slot = by_mun[cve]
        for role, val in vals.items():
            if val is not None:
                slot[role] = float(val)
        matched += 1

    if all(estatal.get(k) is None for k in ("total_inv", "gob_inv", "desoc_inv", "desec_inv")):
        for role in metric_roles:
            estatal[role] = round(sum(float(v.get(role) or 0.0) for v in by_mun.values()), 2)

    stats = {
        "ok": True,
        "cve_ent": home,
        "municipalities": len(by_mun),
        "matched_names": matched,
        "unmatched": unmatched[:30],
        "unmatched_count": len(unmatched),
        "municipal_with_values": sum(
            1 for v in by_mun.values() if any(float(v.get(k) or 0) != 0 for k in metric_roles)
        ),
        "columns": {k: rows[hdr][i] if i < len(rows[hdr]) else None for k, i in roles.items()},
    }
    return by_mun, estatal, stats


def _assign(row: Dict[str, Any], logical: Dict[str, Any], keys: Sequence[str]) -> None:
    for i, k in enumerate(keys):
        if k in logical:
            row[k] = logical[k]
            continue
        src = DEFAULT_METRIC_KEYS[i] if i < len(DEFAULT_METRIC_KEYS) else k
        row[k] = logical.get(src)


def build_mold_rows(
    by_mun: Dict[str, Dict[str, float]],
    *,
    cve_ent: str,
    estatal: Dict[str, Optional[float]],
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _skeleton(cve_ent)
    rows: List[Dict[str, Any]] = []
    for mun in sorted(set(names) | set(by_mun), key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row: Dict[str, Any] = {"cve_mun": mun, "nom_mun": names.get(mun) or ""}
        logical = {k: src.get(k) for k in DEFAULT_METRIC_KEYS}
        _assign(row, logical, keys)
        rows.append(row)

    def special(label: str, src: Optional[Dict[str, Optional[float]]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"cve_mun": "", "nom_mun": label}
        logical = {k: None if not src else src.get(k) for k in DEFAULT_METRIC_KEYS}
        _assign(out, logical, keys)
        return out

    rows.append(special("Nacional", None))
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


def package_indicator_inversion_publica(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    xls_path = latest_inv_xls_path(profile)
    if not xls_path or not xls_path.is_file():
        return {
            "ok": False,
            "status": "xls_missing",
            "message": "Sin cuadro 24.10 en staging. Ejecute Descargar primero.",
        }

    info = discover_cuadro_24_10(profile)
    data_year = str(
        (info.get("data_year") if info.get("ok") else None)
        or (profile.get("last_download") or {}).get("edition")
        or ""
    )
    folder_year = str(
        (info.get("folder_year") if info.get("ok") else None)
        or (profile.get("last_download") or {}).get("folder_year")
        or data_year
    )
    try:
        by_mun, estatal, stats = parse_cuadro_24_10(xls_path, cve_ent=cve)
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}

    package_id = f"{PACKAGE_PREFIX}-{data_year or folder_year}"[:80]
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
    rows = build_mold_rows(by_mun, cve_ent=cve, estatal=estatal, keys=keys)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))
    manifest = {
        "package_id": package_id,
        "kind": "indicator_inversion_publica",
        "template_id": TEMPLATE_ID,
        "edition": data_year,
        "periodo": data_year,
        "folder_year": folder_year,
        "upc": (info.get("upc") if info.get("ok") else None) or f"mec_{cve}_{folder_year}_24_10",
        "cve_ent": cve,
        "mold_file": mold_name,
        "rows": len(rows),
        "municipal_with_values": stats.get("municipal_with_values"),
        "unmatched_count": stats.get("unmatched_count"),
        "unmatched": stats.get("unmatched"),
        "built_at": _utc_now_iso(),
        "source_url": info.get("url"),
        "title": info.get("title"),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "package_id": package_id,
        "periodo": data_year,
        "cve_ent": cve,
        "mold_path": str(mold_path),
        "stats": stats,
    }
    save_profile(profile)
    note = ""
    if stats.get("unmatched_count"):
        note = f" Sin clave CORE: {stats['unmatched_count']} nombre(s)."
    if not stats.get("municipal_with_values"):
        note += " El cuadro solo trae cobertura estatal; municipios en 0."
    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "message": (
            f"Molde {mold_name} · dato {data_year} · cve_ent={cve} · "
            f"{stats.get('matched_names')} municipios con fila.{note}"
        ),
        "stats": stats,
    }
