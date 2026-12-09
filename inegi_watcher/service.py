"""Orquestación dry-run + payloads health/status."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.profile import load_profile, public_profile_view, save_profile
from inegi_watcher.scrape import (
    annotate_latest_eligibility,
    build_ficha_url,
    build_state_zip_url,
    mark_sole_canonical_latest,
    scrape_catalog,
    select_canonical_latest,
)
from inegi_watcher.sources import list_source_ids, list_sources, source_label


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _enrich_item(profile: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    upc = str(item.get("upc") or "")
    out = dict(item)
    if upc:
        out["ficha_url"] = build_ficha_url(profile, upc)
        try:
            out["state_zip_url"] = build_state_zip_url(profile, upc)
        except ValueError as exc:
            out["state_zip_url"] = None
            out["state_zip_error"] = str(exc)
    return out


def _compare_latest(
    profile: Dict[str, Any], items: list
) -> Dict[str, Any]:
    annotated = annotate_latest_eligibility(items, profile)
    latest = select_canonical_latest(annotated, profile)
    # Una sola fila «Latest: sí» (el canónico); el resto elegible → edición anterior
    annotated = mark_sole_canonical_latest(annotated, latest)
    known = profile.get("last_known") or {}
    known_upc = str(known.get("upc") or "").strip() or None
    latest_upc = str((latest or {}).get("upc") or "").strip() or None
    is_new = bool(latest_upc and latest_upc != known_upc)
    skipped = [it for it in annotated if not it.get("latest_eligible")]
    return {
        "latest": _enrich_item(profile, latest) if latest else None,
        "last_known": known,
        "is_new": is_new,
        "new_upc": latest_upc if is_new else None,
        "items": [_enrich_item(profile, it) for it in annotated],
        "latest_rules": {
            "require_title_year_match": profile.get("latest_require_title_year_match", True),
            "exclude_regex": profile.get("latest_exclude_regex")
            or r"(?i)\b(censo|encuesta)\b",
            "skipped_count": len(skipped),
            "eligible_count": sum(1 for it in annotated if it.get("latest_eligible")),
        },
        "raw_first": _enrich_item(profile, annotated[0]) if annotated else None,
    }


def run_dry_run(*, force: bool = False, accept_latest: bool = False) -> Dict[str, Any]:
    """
    Ejecuta scrape, guarda last_run en el perfil.
    Si accept_latest=True, actualiza last_known al ítem más reciente detectado
    (útil tras revisar manualmente que es la edición canónica).
    """
    sid = get_source_id()
    profile = load_profile(sid)
    # AGEEML: novedad por fecha de corte (no catálogo de productos UPC)
    kind = str(profile.get("pipeline_kind") or "").strip().lower()
    scrape_mode = str(profile.get("scrape_mode") or "").strip().lower()
    if kind == "ageeml" or scrape_mode == "ageeml":
        from inegi_watcher.ageeml_fetch import run_ageeml_dry_run

        return run_ageeml_dry_run(force=force, accept_latest=accept_latest)
    if kind == "denue" or scrape_mode == "denue":
        from inegi_watcher.denue_fetch import run_denue_dry_run

        return run_denue_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_unidades_economicas" or scrape_mode in (
        "denue_ue_indicator",
        "denue_indicator",
    ):
        from inegi_watcher.indicator_unidades_economicas_fetch import (
            run_ue_denue_dry_run,
        )

        return run_ue_denue_dry_run(force=force, accept_latest=accept_latest)
    if kind == "clues" or scrape_mode == "clues":
        from inegi_watcher.clues_fetch import run_clues_dry_run

        return run_clues_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_participacion_vivh":
        from inegi_watcher.indicator_participacion_vivh_fetch import (
            run_cpv_participacion_vivh_dry_run,
        )

        return run_cpv_participacion_vivh_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_servicios_vivh" or scrape_mode in (
        "cpv_iter_servicios",
        "cpv_olap_servicios_csv",
    ):
        from inegi_watcher.indicator_servicios_vivh_fetch import (
            run_cpv_servicios_vivh_dry_run,
        )

        return run_cpv_servicios_vivh_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_crecimiento" or scrape_mode == "cpv_years_triple":
        from inegi_watcher.indicator_crecimiento_fetch import run_cpv_crecimiento_dry_run

        return run_cpv_crecimiento_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_edad_mediana" or scrape_mode == "cpv_years_latest":
        from inegi_watcher.indicator_edad_mediana_fetch import run_cpv_edad_mediana_dry_run

        return run_cpv_edad_mediana_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_escolaridad" or scrape_mode == "cpv_escolaridad":
        from inegi_watcher.indicator_escolaridad_fetch import run_cpv_escolaridad_dry_run

        return run_cpv_escolaridad_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_analfabetismo" or scrape_mode == "cpv_analfabetismo":
        from inegi_watcher.indicator_analfabetismo_fetch import run_cpv_analfabetismo_dry_run

        return run_cpv_analfabetismo_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_poblacion_ocupada" or scrape_mode == "cpv_poblacion_ocupada":
        from inegi_watcher.indicator_poblacion_ocupada_fetch import (
            run_cpv_poblacion_ocupada_dry_run,
        )

        return run_cpv_poblacion_ocupada_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_caracteristicas_economicas" or scrape_mode in (
        "ce_datos_abiertos",
        "ce_caracteristicas",
    ):
        from inegi_watcher.indicator_caracteristicas_economicas_fetch import (
            run_ce_caracteristicas_dry_run,
        )

        return run_ce_caracteristicas_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_superficie_agricultura" or scrape_mode in (
        "amca_tabulado",
        "amca_2016",
        "amca",
    ):
        from inegi_watcher.indicator_superficie_agricultura_fetch import (
            run_amca_superficie_dry_run,
        )

        return run_amca_superficie_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_inversion_publica" or scrape_mode in (
        "mec_integracion_24_10",
        "mec_24_10",
        "inversion_publica",
    ):
        from inegi_watcher.indicator_inversion_publica_fetch import (
            run_inversion_publica_dry_run,
        )

        return run_inversion_publica_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_instituciones_admin" or scrape_mode in (
        "cngmd_est_org_rec",
        "cngmd_instituciones",
        "instituciones_admin",
    ):
        from inegi_watcher.indicator_instituciones_admin_fetch import (
            run_instituciones_admin_dry_run,
        )

        return run_instituciones_admin_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_habitantes_por_policia" or scrape_mode in (
        "cngmd_rec_huma_sp",
        "cngmd_habitantes_policia",
        "habitantes_por_policia",
    ):
        from inegi_watcher.indicator_habitantes_por_policia_fetch import (
            run_habitantes_por_policia_dry_run,
        )

        return run_habitantes_por_policia_dry_run(force=force, accept_latest=accept_latest)
    if kind == "iter_localidad" or scrape_mode in (
        "cpv_iter_localidades",
        "iter_localidades",
        "iter_localidad",
    ):
        from inegi_watcher.iter_localidad_fetch import run_iter_localidades_dry_run

        return run_iter_localidades_dry_run(force=force, accept_latest=accept_latest)
    if kind == "inv_manzana" or scrape_mode in (
        "inv_manzanas",
        "inv_manzana",
    ):
        from inegi_watcher.inv_manzana_fetch import run_inv_manzanas_dry_run

        return run_inv_manzanas_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_viviendas_particulares" or scrape_mode in (
        "cpv_iter_viviendas",
        "viviendas_particulares",
    ):
        from inegi_watcher.indicator_viviendas_particulares_fetch import (
            run_viviendas_particulares_dry_run,
        )

        return run_viviendas_particulares_dry_run(
            force=force, accept_latest=accept_latest
        )
    if kind == "indicator_pobreza" or scrape_mode in (
        "coneval_pobreza_municipal",
        "explorador_pobreza",
    ):
        from inegi_watcher.explorador_pobreza_fetch import run_pobreza_dry_run

        return run_pobreza_dry_run(force=force, accept_latest=accept_latest)
    if kind == "resumen_rezago" or scrape_mode in (
        "coneval_rezago_municipal",
        "explorador_rezago",
    ):
        from inegi_watcher.explorador_rezago_fetch import run_rezago_dry_run

        return run_rezago_dry_run(force=force, accept_latest=accept_latest)
    if kind == "resumen_marginacion" or scrape_mode in (
        "conapo_marginacion_municipal",
        "explorador_marginacion",
    ):
        from inegi_watcher.explorador_marginacion_fetch import run_marginacion_dry_run

        return run_marginacion_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_nacimientos" or scrape_mode == "enr_microdatos":
        from inegi_watcher.indicator_nacimientos_fetch import run_enr_nacimientos_dry_run

        return run_enr_nacimientos_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_defunciones" or scrape_mode == "edr_microdatos":
        from inegi_watcher.indicator_defunciones_fetch import run_edr_defunciones_dry_run

        return run_edr_defunciones_dry_run(force=force, accept_latest=accept_latest)
    if kind == "indicator_poblacion" or scrape_mode == "cpv_years":
        from inegi_watcher.indicator_poblacion_fetch import run_cpv_poblacion_dry_run

        return run_cpv_poblacion_dry_run(force=force, accept_latest=accept_latest)

    if not profile.get("enabled") and not force:
        result = {
            "ok": True,
            "source_id": sid,
            "skipped": True,
            "status": "disabled",
            "message": "Watcher deshabilitado en el perfil (enabled=false).",
            "ran_at": _utc_now_iso(),
            "items": [],
            "comparison": _compare_latest(profile, []),
        }
        profile["last_run"] = {
            "ran_at": result["ran_at"],
            "ok": True,
            "status": "disabled",
            "message": result["message"],
            "items_count": 0,
            "latest": None,
            "is_new": False,
        }
        save_profile(profile)
        return result

    scraped = scrape_catalog(profile)
    raw_items = list(scraped.get("items") or [])
    comparison = _compare_latest(profile, raw_items)
    items = list(comparison.get("items") or [])
    status = "ok"
    if not scraped.get("ok"):
        status = "error"
    elif scraped.get("error") == "NO_ITEMS":
        status = "empty"
    elif comparison.get("is_new"):
        status = "new_edition"

    ran_at = _utc_now_iso()
    last_run = {
        "ran_at": ran_at,
        "ok": bool(scraped.get("ok")),
        "status": status,
        "message": scraped.get("message"),
        "error": scraped.get("error"),
        "hint": scraped.get("hint"),
        "fetch_url": scraped.get("fetch_url"),
        "http_status": scraped.get("http_status"),
        "items_count": len(items),
        "items_preview": items[:20],
        "latest": comparison.get("latest"),
        "is_new": bool(comparison.get("is_new")),
        "latest_rules": comparison.get("latest_rules"),
    }

    if accept_latest and comparison.get("latest"):
        latest = comparison["latest"]
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest.get("edition"),
            "upc": latest.get("upc"),
        }
        comparison = _compare_latest(profile, raw_items)
        items = list(comparison.get("items") or [])
        last_run["items_preview"] = items[:20]
        last_run["items_count"] = len(items)
        last_run["latest"] = comparison.get("latest")
        last_run["is_new"] = False
        last_run["status"] = "ok" if scraped.get("ok") and items else last_run["status"]
        last_run["accepted_latest"] = True

    profile["last_run"] = last_run
    save_profile(profile)

    return {
        "ok": bool(scraped.get("ok")),
        "source_id": sid,
        "skipped": False,
        "status": last_run["status"],
        "message": last_run.get("message"),
        "error": last_run.get("error"),
        "hint": last_run.get("hint"),
        "ran_at": ran_at,
        "fetch_url": scraped.get("fetch_url"),
        "http_status": scraped.get("http_status"),
        "items": items[:30],
        "items_count": len(items),
        "comparison": comparison,
        "last_known": profile.get("last_known"),
    }


def _health_one(source_id: str) -> Dict[str, Any]:
    with source_context(source_id):
        try:
            profile = load_profile(source_id)
        except Exception as exc:
            return {
                "ok": False,
                "status": "error",
                "source_id": source_id,
                "label": source_label(source_id),
                "message": f"Perfil ilegible: {exc}",
                "last_run_at": None,
                "latest_detected": None,
            }

        last = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else None
        enabled = bool(profile.get("enabled", True))
        base = {
            "source_id": source_id,
            "label": source_label(source_id),
            "enabled": enabled,
        }
        if not enabled:
            return {
                **base,
                "ok": True,
                "status": "disabled",
                "message": "Watcher deshabilitado",
                "last_run_at": (last or {}).get("ran_at"),
                "latest_detected": (last or {}).get("latest"),
                "is_new": False,
            }
        if not last:
            return {
                **base,
                "ok": True,
                "status": "never_run",
                "message": "Sin corridas aún — ejecute dry-run",
                "last_run_at": None,
                "latest_detected": None,
                "is_new": False,
            }
        status = str(last.get("status") or ("ok" if last.get("ok") else "error"))
        module_ok = status in ("ok", "empty", "new_edition", "disabled", "never_run")
        return {
            **base,
            "ok": module_ok,
            "status": status,
            "message": last.get("message") or last.get("error") or status,
            "last_run_at": last.get("ran_at"),
            "latest_detected": last.get("latest"),
            "is_new": bool(last.get("is_new")),
            "hint": last.get("hint"),
        }


def health_payload() -> Dict[str, Any]:
    """Health agregado (todas las fuentes) + detalle de la fuente activa."""
    sources = [_health_one(sid) for sid in list_source_ids()]
    active = get_source_id()
    primary = next((s for s in sources if s.get("source_id") == active), sources[0] if sources else {})
    any_new = any(bool(s.get("is_new")) for s in sources)
    any_err = any(not s.get("ok") for s in sources)
    # El panel de la fuente activa debe reflejar ESA fuente, no un OR global
    # (si no, Crecimiento aparece como new_edition por RNC/CLUES/etc.).
    primary_status = str(primary.get("status") or "ok")
    if any_err and not primary.get("ok"):
        status = "error"
    else:
        status = primary_status
    return {
        "ok": not any_err,
        "status": status,
        "message": primary.get("message") or status,
        "last_run_at": primary.get("last_run_at"),
        "latest_detected": primary.get("latest_detected"),
        "is_new": bool(primary.get("is_new")),
        "is_new_any": any_new,
        "enabled": any(bool(s.get("enabled")) for s in sources),
        "hint": primary.get("hint"),
        "source_id": active,
        "sources": sources,
    }


def status_payload() -> Dict[str, Any]:
    from inegi_watcher.deliver import last_deliver_payload
    from inegi_watcher.download import last_download_payload, staging_root
    from inegi_watcher.package_progress import (
        is_packaging_in_progress,
        mark_stale_packaging_if_needed,
        read_package_progress,
    )
    from inegi_watcher.pipeline import last_pipeline_payload
    from inegi_watcher.territory import resolve_watcher_territory
    from inegi_watcher.worker import scheduler_status

    sid = get_source_id()
    profile = load_profile(sid)
    health = health_payload()
    dl = last_download_payload()
    dv = last_deliver_payload()
    pipe = last_pipeline_payload()
    mark_stale_packaging_if_needed()
    pkg_prog = read_package_progress()
    return {
        "ok": True,
        "source_id": sid,
        "sources": list_sources(),
        "health": health,
        "profile": public_profile_view(profile, source_id=sid),
        "territory": resolve_watcher_territory(profile),
        "last_run": profile.get("last_run"),
        "last_known": profile.get("last_known"),
        "last_download": dl.get("last_download") or profile.get("last_download"),
        "last_package": profile.get("last_package") or dl.get("last_package"),
        "last_deliver": dv.get("last_deliver") or profile.get("last_deliver"),
        "last_pipeline": pipe.get("last_pipeline") or profile.get("last_pipeline"),
        "download_progress": dl.get("progress"),
        "package_progress": pkg_prog,
        "package_in_progress": is_packaging_in_progress(pkg_prog),
        "deliver_progress": dv.get("progress"),
        "deliver_in_progress": bool(dv.get("deliver_in_progress")),
        "pipeline_progress": pipe.get("progress"),
        "pipeline_in_progress": bool(pipe.get("pipeline_in_progress")),
        "scheduler": scheduler_status(),
        "staging_root": str(staging_root()),
    }
