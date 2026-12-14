"""Perfil configurable del watcher INEGI (multi-fuente / source_id)."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_io import catalog_candidate_paths, load_json, save_json_atomic
from inegi_watcher import profile_store
from inegi_watcher.context import get_source_id
from inegi_watcher.sources import (
    DEFAULT_SOURCE_ID,
    default_profile_for,
    list_sources,
    normalize_source_id,
)

logger = logging.getLogger(__name__)

PROFILE_ENV = "INEGI_WATCHER_PROFILE_PATH"
PROFILE_DOMAIN = "visor"
# Legacy singleton (MGN)
LEGACY_PROFILE_FILENAME = "inegi_watcher.json"


def default_profile(source_id: Optional[str] = None) -> Dict[str, Any]:
    sid = normalize_source_id(source_id or get_source_id())
    base = default_profile_for(sid)
    base["source_id"] = sid
    base["source_key"] = sid
    return base


def _watchers_dir_candidates() -> List[Path]:
    """Directorios candidatos para config/visor/watchers/."""
    here = Path(__file__).resolve()
    # app_api/inegi_watcher/profile.py → parents[2]=repo
    repo_root = here.parents[2]
    app_api = here.parents[1]
    out: List[Path] = [
        repo_root / "config" / "visor" / "watchers",
        Path("/config/visor/watchers"),
        app_api / "config" / "visor" / "watchers",
    ]
    seen = set()
    uniq: List[Path] = []
    for p in out:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(p)
    return uniq


def legacy_profile_candidates() -> List[Path]:
    return catalog_candidate_paths(
        PROFILE_ENV,
        PROFILE_DOMAIN,
        filename=LEGACY_PROFILE_FILENAME,
        module_file=Path(__file__),
        levels_to_repo=2,
    )


def profile_candidates(source_id: Optional[str] = None) -> List[Path]:
    sid = normalize_source_id(source_id or get_source_id())
    cands: List[Path] = []
    for d in _watchers_dir_candidates():
        cands.append(d / f"{sid}.json")
    if sid == DEFAULT_SOURCE_ID:
        cands.extend(legacy_profile_candidates())
    return cands


def profile_path(source_id: Optional[str] = None) -> Path:
    sid = normalize_source_id(source_id or get_source_id())
    cands = profile_candidates(sid)
    for p in cands:
        if p.is_file():
            return p
    # Prefer watchers/ path for new writes (first writable parent)
    for p in cands:
        if p.parent.is_dir() or str(p).endswith(f"{sid}.json"):
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                continue
            return p
    return cands[0]


def _merge_defaults(
    raw: Dict[str, Any], *, source_id: Optional[str] = None
) -> Dict[str, Any]:
    sid = normalize_source_id(
        source_id or raw.get("source_id") or get_source_id()
    )
    base = default_profile(sid)
    out = {**base, **(raw or {})}
    lk = raw.get("last_known") if isinstance(raw.get("last_known"), dict) else {}
    base_lk = base.get("last_known") if isinstance(base.get("last_known"), dict) else {}
    out["last_known"] = {**(base_lk or {}), **(lk or {})}
    out["source_id"] = sid
    out["source_key"] = str(out.get("source_key") or sid).strip() or sid
    # Recurrencia calendar (común a todas las fuentes; no requiere estar en cada default_profile).
    if not out.get("schedule_recurrence"):
        out["schedule_recurrence"] = "anual"
    if "schedule_anchor_year" not in out:
        out["schedule_anchor_year"] = None
    return out


_STATE_TTL_S = 2.0
_state_cache: Dict[tuple, tuple] = {}
_state_lock = threading.Lock()


def _cache_key(sid: str) -> tuple:
    return (profile_store._instance_key(), sid)


def _invalidate_state(sid: str) -> None:
    with _state_lock:
        _state_cache.pop(_cache_key(sid), None)


def _load_file_raw(sid: str) -> Optional[Dict[str, Any]]:
    path = profile_path(sid)
    if not path.is_file():
        return None
    try:
        data = load_json(path)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _load_file_profile(sid: str) -> Dict[str, Any]:
    data = _load_file_raw(sid)
    if data is None:
        return default_profile(sid)
    return _merge_defaults(data, source_id=sid)


def _instance_state(sid: str, file_profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Estado de la instancia de la sesión; None = se usa el JSON tal cual (sin almacén en BD,
    o sin instancia en la sesión: CLI / scripts). Con instancia, una BD que no responde es
    error (``WatcherStoreUnavailable``): el JSON del repo trae la entidad de otra instancia.
    """
    key = _cache_key(sid)
    now = time.monotonic()
    with _state_lock:
        hit = _state_cache.get(key)
        if hit and now - hit[0] < _STATE_TTL_S:
            return dict(hit[1])
    st = profile_store.load_state(sid)
    if st is None:
        if not profile_store.store_enabled() or not profile_store._instance_key():
            return None
        if profile_store.legacy_fallback_allowed():
            logger.warning(
                "INEGI_WATCHER_PROFILE_FALLBACK=legacy: el watcher «%s» usa el JSON del repo "
                "porque la BD de la instancia (%s) no respondió.",
                sid,
                profile_store._instance_key(),
            )
            return None
        raise profile_store.WatcherStoreUnavailable(
            "WATCHER_PROFILE_STORE_UNAVAILABLE: la BD de la instancia no entregó el estado "
            f"del watcher «{sid}» ({profile_store._instance_key()}). No se usa el JSON del "
            "repositorio en su lugar; reintente o revise el DSN de la instancia."
        )
    if isinstance(st, profile_store._Missing):
        _, legacy = profile_store.split_profile(file_profile)
        if st.is_impl:
            # Primera lectura en la impl: hereda el estado legacy del JSON.
            st = legacy
            profile_store.save_state(sid, st)
        else:
            st = profile_store.blank_state(file_profile)
    with _state_lock:
        _state_cache[key] = (now, dict(st))
    return st


def load_profile(source_id: Optional[str] = None) -> Dict[str, Any]:
    sid = normalize_source_id(source_id or get_source_id())
    prof = _load_file_profile(sid)
    st = _instance_state(sid, prof)
    if st is None:
        return prof
    recipe, _ = profile_store.split_profile(prof)
    return _merge_defaults({**recipe, **st}, source_id=sid)


def save_profile(
    data: Dict[str, Any], *, source_id: Optional[str] = None
) -> Dict[str, Any]:
    sid = normalize_source_id(
        source_id or data.get("source_id") or get_source_id()
    )
    cleaned = normalize_profile_update(data, source_id=sid)
    path = profile_path(sid)
    # Prefer writing to watchers/{sid}.json (not legacy) when possible
    watchers_preferred = None
    for c in profile_candidates(sid):
        if c.name == f"{sid}.json" and "watchers" in str(c).replace("\\", "/"):
            watchers_preferred = c
            break
    if watchers_preferred is not None:
        path = watchers_preferred
    path.parent.mkdir(parents=True, exist_ok=True)
    if not profile_store.store_enabled():
        save_json_atomic(path, cleaned)
        return cleaned

    recipe, state = profile_store.split_profile(cleaned)
    _invalidate_state(sid)
    if not profile_store.save_state(sid, state):
        raise RuntimeError(
            "WATCHER_PROFILE_STORE: no se pudo guardar el estado del watcher "
            f"«{sid}» en atlas_admin.watcher_profile de la instancia."
        )
    # El JSON solo recibe cambios de receta; el estado legacy que tenga se queda congelado.
    existing = _load_file_raw(sid) or {}
    doc = dict(existing)
    doc.update(recipe)
    if doc != existing:
        save_json_atomic(path, doc)
    return cleaned


def normalize_profile_update(
    data: Dict[str, Any], *, source_id: Optional[str] = None
) -> Dict[str, Any]:
    """Fusiona con el perfil actual; conserva last_* si no vienen en el body."""
    sid = normalize_source_id(
        source_id or data.get("source_id") or get_source_id()
    )
    current = load_profile(sid)
    body = dict(data or {})
    for key in (
        "last_run",
        "last_download",
        "last_package",
        "last_deliver",
        "last_pipeline",
        "last_schedule_tick",
    ):
        if key not in body:
            body[key] = current.get(key)
    if "last_known" not in body:
        body["last_known"] = current.get("last_known")
    elif isinstance(body.get("last_known"), dict):
        body["last_known"] = {
            **(current.get("last_known") or {}),
            **body["last_known"],
        }

    allowed = set(default_profile(sid).keys()) | {
        "state_zip_url_alternates",
        "source_id",
        "rnc_gpkg_layer",
        "schedule_recurrence",
        "schedule_anchor_year",
    }
    merged = {**current}
    for key, val in body.items():
        if key in allowed:
            merged[key] = val

    merged["version"] = 1
    merged["source_id"] = sid
    merged["enabled"] = bool(merged.get("enabled", True))
    merged["schedule_enabled"] = bool(merged.get("schedule_enabled", False))
    mode = str(merged.get("schedule_mode") or "calendar").strip().lower()
    merged["schedule_mode"] = mode if mode in ("calendar", "interval") else "calendar"
    rec_raw = str(merged.get("schedule_recurrence") or "anual").strip().lower()
    rec_aliases = {
        "monthly": "mensual",
        "semestrial": "semestral",
        "semianual": "semestral",
        "semi_anual": "semestral",
        "annual": "anual",
        "yearly": "anual",
        "bienal": "bianual",
        "biannual": "bianual",
        "biennial": "bianual",
        "quinquenial": "quinquenal",
        "decennial": "decenal",
    }
    rec_raw = rec_aliases.get(rec_raw, rec_raw)
    _rec_ok = {
        "mensual",
        "semestral",
        "anual",
        "bianual",
        "quinquenal",
        "decenal",
    }
    merged["schedule_recurrence"] = rec_raw if rec_raw in _rec_ok else "anual"
    try:
        ay = merged.get("schedule_anchor_year")
        if ay in (None, "", 0, "0"):
            merged["schedule_anchor_year"] = None
        else:
            merged["schedule_anchor_year"] = int(ay)
    except (TypeError, ValueError):
        merged["schedule_anchor_year"] = None
    try:
        merged["schedule_month"] = max(1, min(12, int(merged.get("schedule_month") or 12)))
    except (TypeError, ValueError):
        merged["schedule_month"] = 12
    try:
        merged["schedule_day"] = max(1, min(31, int(merged.get("schedule_day") or 1)))
    except (TypeError, ValueError):
        merged["schedule_day"] = 1
    try:
        merged["schedule_window_days"] = max(
            1, min(90, int(merged.get("schedule_window_days") or 21))
        )
    except (TypeError, ValueError):
        merged["schedule_window_days"] = 21
    try:
        merged["schedule_hour_local"] = max(
            0, min(23, int(merged.get("schedule_hour_local") or 6))
        )
    except (TypeError, ValueError):
        merged["schedule_hour_local"] = 6
    merged["auto_pipeline_on_new"] = bool(merged.get("auto_pipeline_on_new", True))
    merged["cleanup_after_deliver"] = bool(merged.get("cleanup_after_deliver", True))
    merged["cleanup_include_packages"] = bool(merged.get("cleanup_include_packages", True))
    try:
        mins = int(merged.get("schedule_interval_minutes") or 360)
        merged["schedule_interval_minutes"] = max(15, min(mins, 24 * 60 * 7))
    except (TypeError, ValueError):
        merged["schedule_interval_minutes"] = 360
    try:
        pmins = int(merged.get("schedule_poll_minutes_in_window") or 360)
        merged["schedule_poll_minutes_in_window"] = max(30, min(pmins, 24 * 60))
    except (TypeError, ValueError):
        merged["schedule_poll_minutes_in_window"] = 360
    cve_raw = str(merged.get("cve_ent") or "").strip()
    merged["cve_ent"] = cve_raw.zfill(2)[:2] if cve_raw else ""
    merged["slug"] = str(merged.get("slug") or "").strip().lower()
    merged["source_key"] = str(merged.get("source_key") or sid).strip() or sid
    try:
        merged["timeout_seconds"] = max(5, min(120, int(merged.get("timeout_seconds") or 25)))
    except (TypeError, ValueError):
        merged["timeout_seconds"] = 25
    # Periodos CAGR (solo si el perfil de la fuente los declara).
    base_for_periods = default_profile(sid)
    for period_key, period_default in (
        ("period_years_prev_prev_to_prev", 10.3233),
        ("period_years_prev_to_latest", 9.7589),
    ):
        if period_key not in base_for_periods:
            continue
        try:
            pv = float(
                merged.get(period_key)
                if merged.get(period_key) is not None
                else base_for_periods.get(period_key, period_default)
            )
            if not (pv > 0):
                pv = float(base_for_periods.get(period_key) or period_default)
            merged[period_key] = pv
        except (TypeError, ValueError):
            merged[period_key] = float(
                base_for_periods.get(period_key) or period_default
            )
    base_urls = default_profile(sid)
    for url_key in (
        "catalog_url",
        "catalog_fetch_url",
        "ficha_url_template",
        "state_zip_url_template",
    ):
        merged[url_key] = str(merged.get(url_key) or base_urls.get(url_key) or "").strip()
    alts = merged.get("state_zip_url_alternates")
    if alts is not None and not isinstance(alts, list):
        merged["state_zip_url_alternates"] = base_urls.get("state_zip_url_alternates")
    return _merge_defaults(merged, source_id=sid)


def public_profile_view(
    profile: Optional[Dict[str, Any]] = None, *, source_id: Optional[str] = None
) -> Dict[str, Any]:
    """Vista para admin (sin secretos)."""
    sid = normalize_source_id(
        source_id
        or (profile or {}).get("source_id")
        or get_source_id()
    )
    p = profile or load_profile(sid)
    return {
        "source_id": sid,
        "enabled": bool(p.get("enabled")),
        "source_key": p.get("source_key"),
        "catalog_url": p.get("catalog_url"),
        "catalog_fetch_url": p.get("catalog_fetch_url"),
        "scrape_mode": p.get("scrape_mode") or "api",
        "pipeline_kind": p.get("pipeline_kind"),
        "api_resultados_url": p.get("api_resultados_url"),
        "api_tema": p.get("api_tema"),
        "api_titg": p.get("api_titg"),
        "api_enti": p.get("api_enti"),
        "api_page_size": p.get("api_page_size"),
        "api_max_pages": p.get("api_max_pages"),
        "ficha_url_template": p.get("ficha_url_template"),
        "state_zip_url_template": p.get("state_zip_url_template"),
        "state_zip_url_alternates": p.get("state_zip_url_alternates") or [],
        "ageeml_fetch_mode": p.get("ageeml_fetch_mode"),
        "ageeml_fec_cor_url": p.get("ageeml_fec_cor_url"),
        "ageeml_fec_pub_url": p.get("ageeml_fec_pub_url"),
        "gaia_base_url": p.get("gaia_base_url"),
        "ageeml_loc_url": p.get("ageeml_loc_url"),
        "ageeml_export_url": p.get("ageeml_export_url"),
        "denue_edition_hint": p.get("denue_edition_hint"),
        "cve_ent": p.get("cve_ent"),
        "slug": p.get("slug"),
        # Relevantes en crecimiento y participación vivh (ignorados en otros perfiles).
        "period_years_prev_prev_to_prev": p.get("period_years_prev_prev_to_prev"),
        "period_years_prev_to_latest": p.get("period_years_prev_to_latest"),
        "template_id": p.get("template_id"),
        "timeout_seconds": p.get("timeout_seconds"),
        "title_include_regex": p.get("title_include_regex"),
        "upc_regex": p.get("upc_regex"),
        "latest_require_title_year_match": bool(
            p.get("latest_require_title_year_match", True)
        ),
        "latest_exclude_regex": p.get("latest_exclude_regex")
        or r"(?i)\b(censo|encuesta)\b",
        "download_timeout_seconds": p.get("download_timeout_seconds") or 7200,
        "schedule_enabled": bool(p.get("schedule_enabled")),
        "schedule_mode": p.get("schedule_mode") or "calendar",
        "schedule_recurrence": p.get("schedule_recurrence") or "anual",
        "schedule_anchor_year": p.get("schedule_anchor_year"),
        "schedule_month": p.get("schedule_month") or 12,
        "schedule_day": p.get("schedule_day") or 1,
        "schedule_window_days": p.get("schedule_window_days") or 21,
        "schedule_hour_local": p.get("schedule_hour_local")
        if p.get("schedule_hour_local") is not None
        else 6,
        "schedule_interval_minutes": p.get("schedule_interval_minutes") or 360,
        "schedule_poll_minutes_in_window": p.get("schedule_poll_minutes_in_window")
        or 360,
        "auto_pipeline_on_new": bool(p.get("auto_pipeline_on_new", True)),
        "cleanup_after_deliver": bool(p.get("cleanup_after_deliver", True)),
        "cleanup_include_packages": bool(p.get("cleanup_include_packages", True)),
        "timezone": "America/Mexico_City",
        "timezone_note": "Hora Ciudad de México (UTC−6, sin DST)",
        "user_agent": p.get("user_agent"),
        "last_known": p.get("last_known") or {},
        "last_download": p.get("last_download"),
        "last_package": p.get("last_package"),
        "last_deliver": p.get("last_deliver"),
        "last_pipeline": p.get("last_pipeline"),
        "last_schedule_tick": p.get("last_schedule_tick"),
        "profile_path": str(profile_path(sid)),
        "sources": list_sources(),
    }
