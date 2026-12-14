"""Receta CPV Excel → molde_socio_crecimiento.xlsx (dist_porc / creci_*).

Roles temporales (sin hardcodear años):
  latest          → población del censo más reciente (p. ej. 2020)
  prev_latest     → censo anterior (p. ej. 2010)
  prev_prev_latest→ censo previo al anterior (p. ej. 2000)

Columnas de salida fijas (contrato BD / catálogo):
  dist_porc, creci_00_10, creci_10_20
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_crecimiento_fetch import staging_cpv_dir
from inegi_watcher.indicator_poblacion_adapt import extract_municipal_poblacion
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_crecimiento import PACKAGE_PREFIX, TEMPLATE_ID

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_year_path(year: int, cve_ent: str) -> Optional[Path]:
    root = staging_cpv_dir()
    for ext in (".xlsx", ".xls"):
        p = root / f"cpv{year}_poblacion_{cve_ent}{ext}"
        if p.is_file():
            return p
    return None


def _period_years(profile: Dict[str, Any], key: str, default: float) -> float:
    raw = profile.get(key)
    try:
        val = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        val = float(default)
    if not math.isfinite(val) or val <= 0:
        return float(default)
    return val


def _cagr_percent(p_new: Optional[int], p_old: Optional[int], years: float) -> Optional[float]:
    """((p_new/p_old)^(1/years)-1)*100 redondeado a 1 decimal."""
    if p_new is None or p_old is None:
        return None
    if p_old <= 0 or years <= 0:
        return None
    try:
        ratio = float(p_new) / float(p_old)
        if ratio <= 0:
            return None
        return round((ratio ** (1.0 / years) - 1.0) * 100.0, 1)
    except (OverflowError, ValueError, ZeroDivisionError):
        return None


def _dist_porc(pob: Optional[int], total: int) -> Optional[float]:
    if pob is None or total <= 0:
        return None
    return round((float(pob) / float(total)) * 100.0, 2)


def _extract_for_year(
    path: Optional[Path], profile: Dict[str, Any], year: int
) -> Dict[str, Dict[str, Any]]:
    """Extrae población municipal según la cadena ``municipal_pop_providers`` del perfil.

    ``cpv_tabulado`` usa el XLSX de INEGI; ``iter_csv`` es el respaldo (ITER) cuando
    el tabulado no existe para esa entidad. El primero que devuelve datos gana.
    """
    y = int(year)
    prof = dict(profile or {})
    if y < 2010:
        hints = list(prof.get("cpv_sheet_hints_2000") or ["POB2"])
        # También aceptar nombre completo CPyV2000_Gro_POB2 vía substring POB2
        abbr2000 = None
        try:
            from inegi_watcher.sources.indicadores_crecimiento import CVE_ENT_ABBR_2000

            from inegi_watcher.cpv_abbr import cve_ent_from_profile

            abbr2000 = CVE_ENT_ABBR_2000.get(cve_ent_from_profile(prof))
        except Exception:  # noqa: BLE001
            abbr2000 = None
        if abbr2000:
            hints = [f"CPyV{y}_{abbr2000}_POB2", *hints]
        prof["cpv_sheet_hints"] = hints
        prof["cpv_title_include"] = str(
            prof.get("cpv_title_include_2000")
            or "población total por municipio, edad desplegada"
        )

    from inegi_watcher.cpv_abbr import cve_ent_from_profile

    want = cve_ent_from_profile(prof)
    providers = [str(p) for p in (prof.get("municipal_pop_providers") or ["cpv_tabulado"])]
    last_err: Optional[Exception] = None
    for prov in providers:
        try:
            if prov == "cpv_tabulado":
                if not path or not Path(path).is_file():
                    raise FileNotFoundError(f"CPV_FILE_MISSING:{y}:{want}")
                data = extract_municipal_poblacion(Path(path), prof)
            elif prov == "iter_csv":
                from inegi_watcher.iter_municipal import municipal_population_from_iter

                data = municipal_population_from_iter(y, prof)
            else:
                continue
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
        # Si vino libro NAL, filtrar por cve_ent del perfil.
        if want and any(r.get("cve_ent") for r in data.values()):
            filtered = {
                k: v
                for k, v in data.items()
                if not v.get("cve_ent") or str(v.get("cve_ent")).zfill(2) == want
            }
            if filtered:
                return filtered
        return data
    raise last_err or ValueError(f"NO_POPULATION_PROVIDER:{y}")


def build_molde_rows(
    *,
    latest_map: Dict[str, Dict[str, Any]],
    prev_map: Dict[str, Dict[str, Any]],
    prev_prev_map: Dict[str, Dict[str, Any]],
    period_prev_prev_to_prev: float,
    period_prev_to_latest: float,
) -> List[Dict[str, Any]]:
    keys = sorted(
        set(latest_map) | set(prev_map) | set(prev_prev_map),
        key=lambda k: int(k),
    )
    total_latest = sum(
        int(v.get("pob_tot") or 0)
        for v in latest_map.values()
        if v.get("pob_tot") is not None
    )
    rows: List[Dict[str, Any]] = []
    for cve in keys:
        a = latest_map.get(cve) or {}
        b = prev_map.get(cve) or {}
        c = prev_prev_map.get(cve) or {}
        pob_latest = a.get("pob_tot")
        pob_prev = b.get("pob_tot")
        pob_prev_prev = c.get("pob_tot")
        rows.append(
            {
                "cve_mun": cve,
                "nom_mun": a.get("nom_mun") or b.get("nom_mun") or c.get("nom_mun") or "",
                "dist_porc": _dist_porc(
                    int(pob_latest) if pob_latest is not None else None,
                    total_latest,
                ),
                # Nombre histórico: CAGR prev_prev → prev (p. ej. 2000→2010)
                "creci_00_10": _cagr_percent(
                    int(pob_prev) if pob_prev is not None else None,
                    int(pob_prev_prev) if pob_prev_prev is not None else None,
                    period_prev_prev_to_prev,
                ),
                # Nombre histórico: CAGR prev → latest (p. ej. 2010→2020)
                "creci_10_20": _cagr_percent(
                    int(pob_latest) if pob_latest is not None else None,
                    int(pob_prev) if pob_prev is not None else None,
                    period_prev_to_latest,
                ),
                # Auxiliares (no van al molde; útiles en manifest/debug)
                "_pob_latest": pob_latest,
                "_pob_prev": pob_prev,
                "_pob_prev_prev": pob_prev_prev,
            }
        )
    return rows


def write_molde_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", "dist_porc", "creci_00_10", "creci_10_20"]
    ws.append(headers)
    for r in rows:
        ws.append(
            [
                str(r.get("cve_mun") or ""),
                r.get("nom_mun") or "",
                r.get("dist_porc"),
                r.get("creci_00_10"),
                r.get("creci_10_20"),
            ]
        )
    for cell in ws["A"][1:]:
        cell.number_format = "@"
        cell.value = str(cell.value or "").zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_crecimiento(*, force: bool = False) -> Dict[str, Any]:
    """Empaqueta molde_socio_crecimiento.xlsx listo para Data Refresh."""
    profile = load_profile()
    from inegi_watcher.cpv_abbr import cve_ent_from_profile

    cve = cve_ent_from_profile(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(last_dl.get("edition") or "").strip()
    if not edition or edition.count("|") < 2:
        files = sorted(staging_cpv_dir().glob(f"cpv*_poblacion_{cve}.*"))
        years: List[int] = []
        for f in files:
            m = re.search(r"cpv(\d{4})_", f.name)
            if m:
                years.append(int(m.group(1)))
        years = sorted(set(years), reverse=True)
        if len(years) < 3:
            return {
                "ok": False,
                "status": "missing_downloads",
                "message": (
                    "Faltan tabulados CPV en staging (latest+prev+prev_prev). "
                    "Descargue primero."
                ),
            }
        edition = f"{years[0]}|{years[1]}|{years[2]}"

    parts = edition.split("|")
    ly, py, ppy = int(parts[0]), int(parts[1]), int(parts[2])
    latest_path = _resolve_year_path(ly, cve)
    prev_path = _resolve_year_path(py, cve)
    prev_prev_path = _resolve_year_path(ppy, cve)

    years_older = _period_years(profile, "period_years_prev_prev_to_prev", 10.3233)
    years_newer = _period_years(profile, "period_years_prev_to_latest", 9.7589)

    package_id = f"{PACKAGE_PREFIX}-{edition.replace('|', '-')}"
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

    latest_map = _extract_for_year(latest_path, profile, ly)
    prev_map = _extract_for_year(prev_path, profile, py)
    prev_prev_map = _extract_for_year(prev_prev_path, profile, ppy)
    rows = build_molde_rows(
        latest_map=latest_map,
        prev_map=prev_map,
        prev_prev_map=prev_prev_map,
        period_prev_prev_to_prev=years_older,
        period_prev_to_latest=years_newer,
    )
    blob = write_molde_xlsx(rows)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)
    manifest = {
        "package_id": package_id,
        "kind": "indicator_crecimiento",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "year_latest": ly,
        "year_prev": py,
        "year_prev_prev": ppy,
        "roles": {
            "latest": ly,
            "prev_latest": py,
            "prev_prev_latest": ppy,
        },
        "period_years_prev_prev_to_prev": years_older,
        "period_years_prev_to_latest": years_newer,
        "cve_ent": cve,
        "rows": len(rows),
        "mold_file": mold_name,
        "note": (
            "Contrato fijo: dist_porc=(pob_latest/Σlatest)*100; "
            "creci_00_10=CAGR(prev_prev→prev); creci_10_20=CAGR(prev→latest). "
            "Nombres de columna históricos; renombrar dinámico = pendiente."
        ),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "rows": len(rows),
        "mold_path": str(mold_path),
    }
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {
            "package_id": package_id,
            "path": str(pkg_dir),
            "mold_path": str(mold_path),
            "rows": len(rows),
            "edition": edition,
        },
        "message": f"Molde {TEMPLATE_ID}: {len(rows)} municipios ({edition}).",
        "manifest": manifest,
    }
