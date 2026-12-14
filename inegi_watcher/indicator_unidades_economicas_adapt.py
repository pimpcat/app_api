"""DENUE (capa o ZIP) → molde eco_unidades_economicas (ue_den; CORE-driven)."""

from __future__ import annotations

import json
import logging
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_unidades_economicas_fetch import latest_ue_denue_zip_paths
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_unidades_economicas import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory
from tables import T_DENUE

logger = logging.getLogger(__name__)

_MESES_ES = {
    1: "Ene",
    2: "Feb",
    3: "Mar",
    4: "Abr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dic",
}
_MESES_LARGO = {
    1: "Enero",
    2: "Febrero",
    3: "Marzo",
    4: "Abril",
    5: "Mayo",
    6: "Junio",
    7: "Julio",
    8: "Agosto",
    9: "Septiembre",
    10: "Octubre",
    11: "Noviembre",
    12: "Diciembre",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pad3(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(3)[-3:] if s else ""


def edition_label_from_denue(edition: Optional[str]) -> Dict[str, str]:
    """2026/11 → labels mes-año (sin inventar día)."""
    raw = str(edition or "").strip()
    m = re.match(r"^(\d{4})\s*/\s*(\d{1,2})$", raw)
    if m:
        year = m.group(1)
        month = int(m.group(2))
        if 1 <= month <= 12:
            return {
                "periodo": year,
                "edition": f"{year}/{month:02d}",
                "yyyymm": f"{year}{month:02d}",
                "label_corto": f"{_MESES_ES[month]} {year}",
                "label_largo": f"{_MESES_LARGO[month]} {year}",
            }
    digits = re.sub(r"\D", "", raw)
    if len(digits) >= 6:
        year = digits[:4]
        month = int(digits[4:6])
        if 1 <= month <= 12:
            return {
                "periodo": year,
                "edition": f"{year}/{month:02d}",
                "yyyymm": digits[:6],
                "label_corto": f"{_MESES_ES[month]} {year}",
                "label_largo": f"{_MESES_LARGO[month]} {year}",
            }
    if len(digits) >= 4:
        year = digits[:4]
        return {
            "periodo": year,
            "edition": year,
            "yyyymm": year,
            "label_corto": year,
            "label_largo": year,
        }
    return {
        "periodo": "",
        "edition": raw or "DENUE",
        "yyyymm": "",
        "label_corto": raw or "DENUE",
        "label_largo": raw or "DENUE",
    }


def metric_keys() -> Tuple[str, ...]:
    try:
        from amigo.mold_maps import role_metric_keys

        keys = role_metric_keys(
            TEMPLATE_ID, defaults=DEFAULT_METRIC_KEYS, min_roles=len(DEFAULT_METRIC_KEYS)
        )
        if len(keys) >= len(DEFAULT_METRIC_KEYS):
            return tuple(str(k) for k in keys[: len(DEFAULT_METRIC_KEYS)])
    except Exception as exc:  # noqa: BLE001
        logger.warning("UE metric keys desde CORE falló (%s); defaults", exc)
    return DEFAULT_METRIC_KEYS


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
        logger.warning("skeleton municipal UE: %s", exc)
    return out


def counts_from_geo_c_denue() -> Tuple[Dict[str, int], Dict[str, Any]]:
    """COUNT(*) por cve_mun desde geo.c_denue (misma fuente que municipio_conteos)."""
    try:
        from database import get_geo_db
    except Exception as exc:  # noqa: BLE001
        return {}, {"ok": False, "source": "geo.c_denue", "error": str(exc)}

    try:
        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1
                      FROM information_schema.tables
                     WHERE table_schema = 'geo' AND table_name = %s
                     LIMIT 1
                    """,
                    (T_DENUE,),
                )
                if not cur.fetchone():
                    return {}, {
                        "ok": False,
                        "source": "geo.c_denue",
                        "error": "table_missing",
                    }
                cur.execute(
                    f"""
                    SELECT cve_mun::text AS cve_mun, COUNT(*)::int AS n
                      FROM geo.{T_DENUE}
                     WHERE cve_mun IS NOT NULL
                     GROUP BY 1
                    """
                )
                out: Dict[str, int] = {}
                for row in cur.fetchall() or []:
                    mun = _pad3(row.get("cve_mun"))
                    if mun and mun != "000":
                        out[mun] = int(row.get("n") or 0)
                return out, {
                    "ok": True,
                    "source": "geo.c_denue",
                    "municipalities": len(out),
                    "total": sum(out.values()),
                }
    except Exception as exc:  # noqa: BLE001
        logger.warning("counts_from_geo_c_denue: %s", exc)
        return {}, {"ok": False, "source": "geo.c_denue", "error": str(exc)[:300]}


def counts_from_denue_zip(zip_path: Path) -> Tuple[Dict[str, int], Dict[str, Any]]:
    """Fallback: contar DBF del SHP DENUE dentro del ZIP estatal."""
    try:
        import shapefile  # pyshp
    except ImportError as exc:
        return {}, {
            "ok": False,
            "source": "denue_zip",
            "error": f"pyshp requerido: {exc}",
        }

    with zipfile.ZipFile(zip_path) as zf:
        stems: List[str] = []
        for name in zf.namelist():
            base = name.replace("\\", "/").split("/")[-1]
            low = base.lower()
            if low.endswith(".shp"):
                stems.append(low[:-4])
        if not stems:
            return {}, {"ok": False, "source": "denue_zip", "error": "no_shp"}
        stem = next((s for s in stems if "denue" in s), stems[0])
        members = [
            n
            for n in zf.namelist()
            if n.replace("\\", "/").split("/")[-1].lower().startswith(stem + ".")
        ]
        with tempfile.TemporaryDirectory(prefix="denue_ue_") as tmp:
            tmp_p = Path(tmp)
            for mem in members:
                base = mem.replace("\\", "/").split("/")[-1]
                (tmp_p / base).write_bytes(zf.read(mem))
            shp = next(tmp_p.glob("*.shp"), None)
            if not shp:
                return {}, {"ok": False, "source": "denue_zip", "error": "shp_extract_failed"}
            encoding = "utf-8"
            cpg = shp.with_suffix(".cpg")
            if cpg.is_file():
                encoding = cpg.read_text(encoding="utf-8", errors="ignore").strip() or "utf-8"
            encodings: List[str] = [encoding, "utf-8", "cp1252", "latin-1"]
            encodings = [e for i, e in enumerate(encodings) if e and e not in encodings[:i]]
            last_exc: Optional[Exception] = None
            for enc in encodings:
                try:
                    reader = shapefile.Reader(str(shp.with_suffix("")), encoding=enc)
                except TypeError:
                    reader = shapefile.Reader(str(shp.with_suffix("")), encoding=enc)
                try:
                    fields = [f[0].lower() for f in reader.fields[1:]]
                    mun_idx = None
                    for cand in ("cve_mun", "cve_municipio", "municipio", "cvegeo"):
                        if cand in fields:
                            mun_idx = fields.index(cand)
                            break
                    if mun_idx is None:
                        return {}, {
                            "ok": False,
                            "source": "denue_zip",
                            "error": f"no_cve_mun_field fields={fields[:12]}",
                        }
                    out: Dict[str, int] = {}
                    for rec in reader.iterRecords():
                        raw = rec[mun_idx] if mun_idx < len(rec) else None
                        mun = _pad3(raw)
                        # cvegeo 5 dígitos → últimos 3
                        if len(re.sub(r"\D", "", str(raw or ""))) >= 5:
                            digits = re.sub(r"\D", "", str(raw or ""))
                            mun = digits[-3:].zfill(3)
                        if not mun or mun == "000":
                            continue
                        out[mun] = out.get(mun, 0) + 1
                    return out, {
                        "ok": True,
                        "source": "denue_zip",
                        "municipalities": len(out),
                        "total": sum(out.values()),
                        "stem": stem,
                        "encoding": enc,
                    }
                except UnicodeDecodeError as exc:
                    last_exc = exc
                    continue
                finally:
                    reader.close()
            return {}, {
                "ok": False,
                "source": "denue_zip",
                "error": f"dbf_encoding: {last_exc}"[:300],
            }


def counts_from_denue_zips(
    zip_paths: Sequence[Path],
) -> Tuple[Dict[str, int], Dict[str, Any]]:
    """Fallback multi-parte: suma los conteos de todas las partes del ZIP DENUE."""
    total: Dict[str, int] = {}
    parts: List[Dict[str, Any]] = []
    for zp in zip_paths:
        counts, stats = counts_from_denue_zip(Path(zp))
        parts.append({**stats, "path": str(zp)})
        if not stats.get("ok"):
            return {}, {
                "ok": False,
                "source": "denue_zip",
                "error": stats.get("error") or f"parte ilegible: {Path(zp).name}",
                "parts": parts,
            }
        for k, v in counts.items():
            total[k] = total.get(k, 0) + v
    return total, {
        "ok": True,
        "source": "denue_zip",
        "parts": len(parts),
        "municipalities": len(total),
        "total": sum(total.values()),
    }


def resolve_ue_counts(
    *, zip_path: Optional[Path] = None, zip_paths: Optional[Sequence[Path]] = None
) -> Tuple[Dict[str, int], Dict[str, Any]]:
    counts, stats = counts_from_geo_c_denue()
    if stats.get("ok") and counts:
        return counts, stats
    paths = [Path(p) for p in (zip_paths or []) if Path(p).is_file()]
    if not paths and zip_path and zip_path.is_file():
        paths = [zip_path]
    if len(paths) > 1:
        return counts_from_denue_zips(paths)
    if paths:
        return counts_from_denue_zip(paths[0])
    return {}, {
        "ok": False,
        "source": "none",
        "error": "Sin geo.c_denue ni ZIP DENUE para contar ue_den.",
        "geo_stats": stats,
    }


def build_mold_rows(
    counts: Dict[str, int],
    *,
    cve_ent: str,
    keys: Sequence[str],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    mun_keys = set(names.keys()) | set(counts.keys())
    metric = keys[0] if keys else "ue_den"
    rows: List[Dict[str, Any]] = []
    total = 0
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        n = int(counts.get(mun) or 0)
        total += n
        row: Dict[str, Any] = {
            "cve_mun": mun,
            "nom_mun": names.get(mun) or "",
            metric: n,
        }
        # Si CORE reordena/renombra, rellenar todas las claves pedidas
        for k in keys:
            if k not in row:
                row[k] = n if k == metric else None
        rows.append(row)

    nac: Dict[str, Any] = {"cve_mun": "", "nom_mun": "Nacional"}
    est: Dict[str, Any] = {"cve_mun": "", "nom_mun": "Estatal"}
    for k in keys:
        nac[k] = None  # ZIP estatal: sin nacional
        est[k] = total
    rows.append(nac)
    rows.append(est)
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
        val = str(cell.value or "").strip()
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
        else:
            cell.value = val
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_unidades_economicas(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = terr["cve_ent"]

    zip_paths = latest_ue_denue_zip_paths(profile)
    counts, count_stats = resolve_ue_counts(zip_paths=zip_paths)
    if not count_stats.get("ok") or not counts:
        return {
            "ok": False,
            "status": "counts_missing",
            "message": count_stats.get("error")
            or "Sin conteos DENUE (aplique c_denue o descargue el ZIP).",
            "stats": count_stats,
            "zip_path": str(zip_paths[0]) if zip_paths else None,
            "zip_paths": [str(p) for p in zip_paths],
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    denue_meta: Dict[str, Any] = {}
    try:
        from inegi_watcher.context import source_context
        from inegi_watcher.profile import load_profile as _load

        with source_context("denue"):
            dp = _load()
        dld = dp.get("last_download") if isinstance(dp.get("last_download"), dict) else {}
        dlr = dp.get("last_run") if isinstance(dp.get("last_run"), dict) else {}
        dlatest = dlr.get("latest") if isinstance(dlr.get("latest"), dict) else {}
        denue_meta = {**dlatest, **dld}
    except Exception:  # noqa: BLE001
        denue_meta = {}

    edition = str(
        ld.get("edition")
        or latest.get("edition")
        or denue_meta.get("edition")
        or profile.get("denue_edition_hint")
        or ""
    ).strip()
    ed = edition_label_from_denue(edition)
    upc = str(ld.get("upc") or latest.get("upc") or denue_meta.get("upc") or ed["yyyymm"] or "denue")
    package_id = f"{PACKAGE_PREFIX}-{ed.get('yyyymm') or 'denue'}"[:80]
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
    rows = build_mold_rows(counts, cve_ent=cve, keys=keys)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows, keys=keys))

    mun_n = len([r for r in rows if str(r.get("cve_mun") or "").isdigit()])
    count_source = str(count_stats.get("source") or "")
    warnings: List[str] = []
    if count_source != "geo.c_denue":
        warnings.append(
            "Sin capa geo.c_denue aplicable: el molde se armó desde el ZIP DENUE. "
            "KPI Inicio (n_denue) y tiles pueden quedar desfasados hasta que corra "
            "el watcher espacial DENUE (Visor). Este pipe no lanza el espacial."
        )
    manifest = {
        "package_id": package_id,
        "kind": "indicator_unidades_economicas",
        "template_id": TEMPLATE_ID,
        "edition": ed.get("edition") or edition,
        "periodo": ed.get("periodo"),
        "yyyymm": ed.get("yyyymm"),
        "label_corto": ed.get("label_corto"),
        "label_largo": ed.get("label_largo"),
        "upc": upc,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "metric_keys": list(keys),
        "rows_municipal": mun_n,
        "total_ue": sum(int(counts.get(m) or 0) for m in counts),
        "count_source": count_stats.get("source"),
        "count_stats": count_stats,
        "warnings": warnings,
        "mold_file": mold_name,
        "zip_path": str(zip_paths[0]) if zip_paths else None,
        "zip_paths": [str(p) for p in zip_paths],
        "note": (
            f"DENUE {ed.get('edition')}: ue_den por municipio "
            f"(fuente conteo={count_stats.get('source')}); "
            "Estatal=suma; Nacional vacío."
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
        "periodo": manifest["periodo"],
        "cve_ent": cve,
        "rows_municipal": mun_n,
        "metric_keys": list(keys),
        "mold_path": str(mold_path),
        "count_source": count_stats.get("source"),
        "warnings": warnings,
        "message": (
            f"Paquete {package_id}: {mun_n} mun · total ue_den="
            f"{manifest['total_ue']} ({count_stats.get('source')})."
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
        "periodo": manifest["periodo"],
        "rows_municipal": mun_n,
        "mold_path": str(mold_path),
        "count_source": count_stats.get("source"),
    }
    save_profile(profile)
    return result
