"""AMCA cuadro 07 → molde eco_superficie_agricultura (territorio activo; CORE-driven)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_superficie_agricultura_fetch import (
    edition_from_profile,
    latest_amca_xlsx_path,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_superficie_agricultura import (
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


# AMCA 07: "12 Gro" / "00 Nal" / "001 Acapulco de Juárez" (clave al inicio, no columna aparte).
_CODE_ENT_RE = re.compile(r"^(\d{2})(?:\s|$)")
_CODE_MUN_RE = re.compile(r"^(\d{3})(?:\s|$)")


def _to_float2(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    raw = str(v).strip().replace(",", "").replace(" ", "")
    if not raw or raw.casefold() in {"*", "n.d.", "nd", "na", "ns", "-"}:
        return None
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return None


def metric_keys() -> Tuple[str, ...]:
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
        logger.warning("AMCA metric keys desde CORE falló (%s); defaults", exc)
    return DEFAULT_METRIC_KEYS


def _find_header_row(rows: List[List[Any]], *, max_scan: int = 40) -> int:
    """Fila de encabezados cortos (Municipio + Entidad/Cultivo).

    El título del cuadro trae «entidad federativa» y «municipio» en una sola
    celda de prosa; eso no es la fila de columnas.
    """
    for i, row in enumerate(rows[:max_scan]):
        shorts = [f for f in (_fold(c) for c in row) if f and len(f) <= 40]
        has_mun = any(f == "municipio" or (f.startswith("municipio") and "entidad" not in f) for f in shorts)
        has_ent = any(f in {"entidad federativa", "entidad"} for f in shorts)
        has_cul = any(f == "cultivo" or f.startswith("cultivo") for f in shorts)
        if has_mun and (has_ent or has_cul) and len(shorts) >= 3:
            return i
    return -1


def _spans_right(label: str) -> bool:
    """Encabezado de grupo INEGI (celda combinada hacia la derecha)."""
    if not label:
        return False
    if any(k in label for k in ("cielo", "sembrad", "temporal", "riego")):
        return True
    return label == "numero" or label.startswith("numero")


def _header_band(rows: List[List[Any]], hdr_i: int, *, max_rows: int = 6) -> List[List[Any]]:
    band: List[List[Any]] = []
    for row in rows[hdr_i : hdr_i + max_rows]:
        cells = list(row or [])
        first = str(cells[0] or "").strip() if cells else ""
        if band and _CODE_ENT_RE.match(first):
            break
        band.append(cells)
    return band


def _stacked_labels(band: List[List[Any]]) -> List[List[str]]:
    """Apila encabezados multi-fila; rellena a la derecha solo grupos combinados."""
    width = max((len(r) for r in band), default=0)
    width = min(max(width, 1), 24)
    filled: List[List[str]] = []
    for row in band:
        out: List[str] = []
        carry = ""
        for i in range(width):
            raw = row[i] if i < len(row) else None
            label = _fold(raw)
            if label:
                carry = label
                out.append(label)
            elif _spans_right(carry):
                out.append(carry)
            else:
                out.append("")
        filled.append(out)
    stacks: List[List[str]] = []
    for i in range(width):
        labels: List[str] = []
        for row in filled:
            lab = row[i]
            if lab and (not labels or labels[-1] != lab):
                labels.append(lab)
        stacks.append(labels)
    return stacks


def _roles_from_stacks(stacks: List[List[str]]) -> Dict[str, int]:
    """Roles del cuadro 07: hectáreas, no el «Número de terrenos» vecino."""
    out: Dict[str, int] = {}
    for i, labels in enumerate(stacks):
        if not labels:
            continue
        blob = " | ".join(labels)
        if any(x in {"entidad federativa", "entidad"} for x in labels):
            out.setdefault("nom_ent", i)
        if any(x == "municipio" or (x.startswith("municipio") and "entidad" not in x) for x in labels):
            out.setdefault("nom_mun", i)
        if any(x in {"cve_ent", "clave entidad", "clave de la entidad"} for x in labels):
            out.setdefault("cve_ent", i)
        if any(x in {"cve_mun", "clave municipio", "clave del municipio"} for x in labels):
            out.setdefault("cve_mun", i)
        if any(x == "cultivo" or x.startswith("cultivo") for x in labels):
            out.setdefault("cultivo", i)
        if any("entidad" in x and "municipio" in x and "cultivo" in x for x in labels):
            out.setdefault("nom_geo", i)

        is_num = any(x == "numero" or x.startswith("numero") for x in labels)
        is_sup = any(x == "superficie total" for x in labels)
        is_cielo = "cielo" in blob and "sembrad" not in blob
        is_semb = "sembrad" in blob
        is_temp = any("temporal" in x for x in labels)
        is_rieg = any("riego" in x for x in labels)
        is_tot = any(x == "total" for x in labels)
        if is_num and not is_sup:
            continue
        if is_cielo and is_sup:
            out.setdefault("cielo", i)
        elif is_semb and is_temp and is_sup:
            out.setdefault("semb_temp", i)
        elif is_semb and is_rieg and is_sup:
            out.setdefault("semb_rieg", i)
        elif is_semb and is_tot and not is_temp and not is_rieg:
            out.setdefault("semb_tot", i)
    return out


def _is_total_cultivo(v: Any) -> bool:
    f = _fold(v)
    return f in {"total", "totales", "todos", "todas", ""} or f.startswith("total ")


def _cell_at(row: Sequence[Any], cmap: Dict[str, int], role: str) -> Any:
    idx = cmap.get(role)
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _row_cve_ent(row: List[Any], cmap: Dict[str, int]) -> str:
    if "cve_ent" in cmap:
        raw = _cell_at(row, cmap, "cve_ent")
        coded = _CODE_ENT_RE.match(str(raw or "").strip())
        if coded:
            return coded.group(1)
        padded = _pad2(raw)
        if padded and str(raw or "").strip().isdigit():
            return padded
    coded = _CODE_ENT_RE.match(str(_cell_at(row, cmap, "nom_ent") or "").strip())
    return coded.group(1) if coded else ""


def _row_cve_mun(row: List[Any], cmap: Dict[str, int]) -> str:
    if "cve_mun" in cmap:
        raw = _cell_at(row, cmap, "cve_mun")
        coded = _CODE_MUN_RE.match(str(raw or "").strip())
        if coded:
            return coded.group(1)
        text = str(raw or "").strip()
        if text.isdigit():
            return _pad3(text)
    coded = _CODE_MUN_RE.match(str(_cell_at(row, cmap, "nom_mun") or "").strip())
    return coded.group(1) if coded else ""


def _row_nom(row: List[Any], cmap: Dict[str, int]) -> str:
    geo = _cell_at(row, cmap, "nom_geo")
    if geo is not None and str(geo).strip():
        return str(geo).strip()
    mun = _cell_at(row, cmap, "nom_mun")
    return str(mun or "").strip()


def _metric_from_row(row: List[Any], cmap: Dict[str, int], role: str) -> Optional[float]:
    idx = cmap.get(role)
    if idx is None or idx >= len(row):
        return None
    return _to_float2(row[idx])


def parse_amca_07(
    xlsx_path: Path, *, cve_ent: str
) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Any], Dict[str, Optional[float]], Dict[str, Optional[float]]]:
    """
    Agrega por municipio del territorio activo.
    Nacional / Estatal: filas especiales del cuadro o suma municipal.
    """
    from openpyxl import load_workbook

    home = _pad2(cve_ent)
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        raw_rows: List[List[Any]] = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    hdr_i = _find_header_row(raw_rows)
    if hdr_i < 0:
        raise ValueError(f"AMCA_HEADERS_MISSING:{xlsx_path.name}")
    stacks = _stacked_labels(_header_band(raw_rows, hdr_i))
    cmap = _roles_from_stacks(stacks)
    needed = ("nom_mun", "nom_ent", "cielo", "semb_tot", "semb_temp", "semb_rieg")
    missing = [k for k in needed if k not in cmap]
    if missing:
        raise ValueError(f"AMCA_HEADERS_MISSING:{xlsx_path.name}:{','.join(missing)}")

    by_mun: Dict[str, Dict[str, float]] = {}
    nacional: Dict[str, Optional[float]] = {
        "cielo": None,
        "semb_tot": None,
        "semb_temp": None,
        "semb_rieg": None,
    }
    estatal: Dict[str, Optional[float]] = {
        "cielo": None,
        "semb_tot": None,
        "semb_temp": None,
        "semb_rieg": None,
    }
    rows_used = 0
    rows_skipped = 0
    nac_locked = False
    est_locked = False
    metric_keys_row = ("cielo", "semb_tot", "semb_temp", "semb_rieg")

    def _assign(target: Dict[str, Optional[float]]) -> None:
        for k in metric_keys_row:
            if vals[k] is not None:
                target[k] = vals[k]

    for row in raw_rows[hdr_i + 1 :]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        nom = _row_nom(row, cmap)
        ent = _row_cve_ent(row, cmap)
        mun = _row_cve_mun(row, cmap)
        cultivo = str(_cell_at(row, cmap, "cultivo") or "").strip()
        # Fila Total del cuadro: cultivo vacío (la suma oficial). Los cultivos
        # se suman solo si ese municipio no trae fila Total.
        is_tot = (not cultivo) or _is_total_cultivo(cultivo)

        vals = {
            "cielo": _metric_from_row(row, cmap, "cielo"),
            "semb_tot": _metric_from_row(row, cmap, "semb_tot"),
            "semb_temp": _metric_from_row(row, cmap, "semb_temp"),
            "semb_rieg": _metric_from_row(row, cmap, "semb_rieg"),
        }
        if all(v is None for v in vals.values()):
            rows_skipped += 1
            continue

        if ent == "00" and not mun:
            if is_tot and not nac_locked:
                _assign(nacional)
                nac_locked = True
                rows_used += 1
            else:
                rows_skipped += 1
            continue

        if ent == home and not mun:
            if is_tot and not est_locked:
                _assign(estatal)
                est_locked = True
                rows_used += 1
            else:
                rows_skipped += 1
            continue

        if ent != home or not mun or mun == "000":
            rows_skipped += 1
            continue

        slot = by_mun.setdefault(
            mun,
            {
                "cielo": 0.0,
                "semb_tot": 0.0,
                "semb_temp": 0.0,
                "semb_rieg": 0.0,
                "_has_total": 0.0,
                "_nom": "",
            },
        )
        if is_tot:
            slot["_has_total"] = 1.0
            for k in metric_keys_row:
                if vals[k] is not None:
                    slot[k] = float(vals[k])
            if nom:
                slot["_nom"] = nom
        elif not slot.get("_has_total"):
            for k in metric_keys_row:
                if vals[k] is not None:
                    slot[k] = round(float(slot.get(k) or 0.0) + float(vals[k]), 2)
            if nom and not slot.get("_nom"):
                slot["_nom"] = nom
        rows_used += 1

    # Limpiar meta
    clean: Dict[str, Dict[str, float]] = {}
    for mun, slot in by_mun.items():
        clean[mun] = {
            "cielo": float(slot.get("cielo") or 0.0),
            "semb_tot": float(slot.get("semb_tot") or 0.0),
            "semb_temp": float(slot.get("semb_temp") or 0.0),
            "semb_rieg": float(slot.get("semb_rieg") or 0.0),
        }

    # Estatal fallback = suma municipal
    if all(estatal.get(k) is None for k in ("cielo", "semb_tot", "semb_temp", "semb_rieg")):
        for k in ("cielo", "semb_tot", "semb_temp", "semb_rieg"):
            estatal[k] = round(sum(v.get(k) or 0.0 for v in clean.values()), 2)

    stats = {
        "ok": True,
        "source": "amca_2016_07",
        "header_row": hdr_i,
        "columns": {
            k: " / ".join(stacks[i]) if i < len(stacks) else None for k, i in cmap.items()
        },
        "municipalities": len(clean),
        "rows_used": rows_used,
        "rows_skipped": rows_skipped,
        "cve_ent": home,
    }
    return clean, stats, nacional, estatal


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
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
        logger.warning("skeleton municipal AMCA: %s", exc)
    return out


def _assign_metrics(
    row: Dict[str, Any], *, logical: Dict[str, Any], keys: Sequence[str]
) -> None:
    defaults = DEFAULT_METRIC_KEYS
    for i, k in enumerate(keys):
        if k in logical:
            row[k] = logical[k]
            continue
        src = defaults[i] if i < len(defaults) else k
        # map logical short → mold keys
        alias = {
            "sup_cieloabtot": "cielo",
            "sup_sembtot": "semb_tot",
            "sup_sembtemp": "semb_temp",
            "sup_sembrieg": "semb_rieg",
        }
        src_short = alias.get(src, src)
        row[k] = logical.get(src) if src in logical else logical.get(src_short)


def build_mold_rows(
    by_mun: Dict[str, Dict[str, float]],
    *,
    cve_ent: str,
    nacional: Dict[str, Optional[float]],
    estatal: Dict[str, Optional[float]],
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    mun_keys = set(names.keys()) | set(by_mun.keys())
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row: Dict[str, Any] = {
            "cve_mun": mun,
            "nom_mun": names.get(mun) or "",
        }
        logical = {
            "sup_cieloabtot": src.get("cielo"),
            "sup_sembtot": src.get("semb_tot"),
            "sup_sembtemp": src.get("semb_temp"),
            "sup_sembrieg": src.get("semb_rieg"),
            "cielo": src.get("cielo"),
            "semb_tot": src.get("semb_tot"),
            "semb_temp": src.get("semb_temp"),
            "semb_rieg": src.get("semb_rieg"),
        }
        _assign_metrics(row, logical=logical, keys=keys)
        rows.append(row)

    def _special(label: str, src: Dict[str, Optional[float]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"cve_mun": "", "nom_mun": label}
        logical = {
            "sup_cieloabtot": src.get("cielo"),
            "sup_sembtot": src.get("semb_tot"),
            "sup_sembtemp": src.get("semb_temp"),
            "sup_sembrieg": src.get("semb_rieg"),
            "cielo": src.get("cielo"),
            "semb_tot": src.get("semb_tot"),
            "semb_temp": src.get("semb_temp"),
            "semb_rieg": src.get("semb_rieg"),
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
        ws.append(
            [str(r.get("cve_mun") or ""), r.get("nom_mun") or "", *[r.get(k) for k in keys]]
        )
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


def package_indicator_superficie_agricultura(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile) or terr["cve_ent"]
    ed = edition_from_profile(profile)

    xlsx_path = latest_amca_xlsx_path(profile)
    if not xlsx_path or not xlsx_path.is_file():
        return {
            "ok": False,
            "status": "xlsx_missing",
            "message": "Sin XLSX AMCA en staging. Ejecute Descargar primero.",
        }

    by_mun, stats, nacional, estatal = parse_amca_07(xlsx_path, cve_ent=str(cve))
    if not by_mun:
        return {
            "ok": False,
            "status": "parse_empty",
            "message": "AMCA 07 sin filas municipales para la entidad activa.",
            "stats": stats,
        }

    package_id = f"{PACKAGE_PREFIX}-{ed}"[:80]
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

    keys = metric_keys()
    rows = build_mold_rows(
        by_mun, cve_ent=str(cve), nacional=nacional, estatal=estatal, keys=keys
    )
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))

    mun_n = len([r for r in rows if str(r.get("cve_mun") or "").isdigit()])
    manifest = {
        "package_id": package_id,
        "kind": "indicator_superficie_agricultura",
        "template_id": TEMPLATE_ID,
        "edition": ed,
        "periodo": ed,
        "upc": f"amca_{ed}_07",
        "cuadro": "AMCA_2016_07" if ed == "2016" else f"AMCA_{ed}_07",
        "cve_ent": _pad2(cve),
        "slug": terr.get("slug"),
        "metric_keys": list(keys),
        "rows_municipal": mun_n,
        "xlsx_path": str(xlsx_path),
        "parse_stats": stats,
        "mold_file": mold_name,
        "note": (
            f"AMCA {ed} cuadro 07: cielo abierto + sembrada estimada "
            f"(temporal/riego) por municipio de cve_ent={_pad2(cve)}; "
            "Nacional/Estatal del cuadro o suma."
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
        "edition": ed,
        "periodo": ed,
        "cve_ent": _pad2(cve),
        "rows_municipal": mun_n,
        "metric_keys": list(keys),
        "mold_path": str(mold_path),
        "message": (
            f"Paquete {package_id}: {mun_n} mun · AMCA {ed} cuadro 07 "
            f"(ent {_pad2(cve)})."
        ),
    }
    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": ed,
        "periodo": ed,
        "rows_municipal": mun_n,
        "mold_path": str(mold_path),
        "cve_ent": _pad2(cve),
    }
    save_profile(profile)
    return result
