"""Prellenado de moldes Refresh desde indicadores.valor (o fallback atlas)."""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from amigo.mold_maps import mold_spec_for_template, resolve_metric_clave
from amigo.settings import get_amigo_settings

logger = logging.getLogger("amigo.mold_fill")


def _prefer_amigo_fill() -> bool:
    try:
        s = get_amigo_settings()
    except Exception:
        return False
    if not s.get("configured"):
        return False
    src = (s.get("indicators_data_source") or "").strip().lower()
    write = (s.get("data_refresh_amigo_write") or "").strip().lower()
    return src in ("amigo", "dual") or write in ("dual", "amigo_only")


def _metric_claves_for_template(
    template_id: str, metrics: Sequence[dict[str, Any]]
) -> list[tuple[str, str]]:
    """
    Lista (header_columna_xlsx, metrica_clave AMIGO).
    header = column del molde (como sale en Excel).
    """
    spec = mold_spec_for_template(template_id)
    if not spec:
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in metrics:
        header = str(m.get("column") or m.get("key") or "").strip()
        if not header or header in seen:
            continue
        candidates = [
            m.get("key"),
            m.get("column"),
            m.get("resolved_column"),
            *(m.get("aliases") or []),
        ]
        hit = None
        for c in candidates:
            if not c:
                continue
            hit = resolve_metric_clave(str(c), spec)
            if hit:
                break
        if not hit:
            continue
        seen.add(header)
        out.append((header, hit[0]))
    return out


def load_municipal_mold_values(
    template_id: str,
    metrics: Sequence[dict[str, Any]],
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    """
    by_mun / nacional / estatal keyed by header de columna del molde.
    """
    empty = {
        "source": "none",
        "by_mun": {},
        "nacional": {},
        "estatal": {},
    }
    pairs = _metric_claves_for_template(template_id, metrics)
    if not pairs:
        return empty
    headers = [h for h, _ in pairs]
    claves = list({c for _, c in pairs})

    if _prefer_amigo_fill():
        try:
            from geography_context.services import resolve_contexto_ent
            from amigo.territory_resolver import TerritoryResolver
            from amigo.value_repository import ValueRepository

            ent = resolve_contexto_ent(cve_ent)
            resolver = TerritoryResolver()
            ctx = resolver.resolve(ent, None)
            ck = ctx.connection_key
            if not ck:
                raise LookupError("sin connection_key")
            vrepo = ValueRepository()
            mun_raw = vrepo.get_municipal_metric_map(ent, claves, connection_key=ck)
            nat_raw = vrepo.get_national_metrics(claves, connection_key=ck)
            est_raw = vrepo.get_entity_metrics(ent, claves, connection_key=ck)

            def _proj(src: dict[str, Any]) -> dict[str, Any]:
                out: dict[str, Any] = {}
                for header, clave in pairs:
                    if clave in src and src[clave] is not None:
                        out[header] = src[clave]
                return out

            by_mun = {mun: _proj(vals) for mun, vals in mun_raw.items()}
            return {
                "source": "amigo",
                "by_mun": by_mun,
                "nacional": _proj(nat_raw),
                "estatal": _proj(est_raw),
                "headers": headers,
                "cve_ent": ent,
            }
        except Exception as exc:
            logger.warning("mold_fill AMIGO falló, fallback atlas: %s", exc)

    # Fallback: tab_municipal en LEGACY atlas (solo instancia legacy GRO)
    try:
        from amigo.settings import get_amigo_settings
        from geography_context.services import resolve_contexto_ent
        from database import get_legacy_atlas_db
        from data_refresh.indicator_refresh import _qident
        from tables import SCHEMA, T_TAB_MUNICIPAL

        ent = resolve_contexto_ent(cve_ent)
        settings = get_amigo_settings()
        src = (settings.get("indicators_data_source") or "legacy").strip().lower()
        default = (settings.get("default_ent") or "").strip().zfill(2)[-2:] if (
            settings.get("default_ent") or ""
        ).strip() else ""
        if src != "legacy" or not default or ent != default:
            return empty

        cols = []
        header_to_resolved: list[tuple[str, str]] = []
        for m in metrics:
            header = str(m.get("column") or "").strip()
            resolved = str(m.get("resolved_column") or "").strip()
            if header and resolved:
                header_to_resolved.append((header, resolved))
                cols.append(f'"{_qident(resolved)}" AS "{_qident(header)}"')
        if not cols:
            return empty
        sql = f"""
            SELECT TRIM(BOTH FROM cve_mun::text) AS cve,
                   TRIM(BOTH FROM nom_mun::text) AS nom,
                   {", ".join(cols)}
              FROM "{SCHEMA}"."{T_TAB_MUNICIPAL}"
        """
        by_mun: dict[str, dict[str, Any]] = {}
        nacional: dict[str, Any] = {}
        estatal: dict[str, Any] = {}
        with get_legacy_atlas_db() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                for r in cur.fetchall() or []:
                    nom = (r.get("nom") or "").strip().lower()
                    vals = {h: r.get(h) for h, _ in header_to_resolved if r.get(h) is not None}
                    if nom == "nacional":
                        nacional = vals
                    elif nom == "estatal":
                        estatal = vals
                    else:
                        from data_refresh.indicator_refresh import _normalize_cve_mun

                        cve = _normalize_cve_mun(r.get("cve"))
                        if cve:
                            by_mun[cve] = vals
        return {
            "source": "atlas",
            "by_mun": by_mun,
            "nacional": nacional,
            "estatal": estatal,
            "headers": headers,
        }
    except Exception as exc:
        logger.warning("mold_fill atlas (LEGACY) omitido/vacío: %s", exc)
        return empty


def load_nacional_mold_values(
    template_id: str,
    metrics: Sequence[dict[str, Any]],
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    """by_ent / nacional / estatal para moldes *__nacional."""
    empty = {
        "source": "none",
        "by_ent": {},
        "nacional": {},
        "estatal": {},
    }
    pairs = _metric_claves_for_template(template_id, metrics)
    if not pairs:
        return empty
    headers = [h for h, _ in pairs]
    claves = list({c for _, c in pairs})

    if _prefer_amigo_fill():
        try:
            from geography_context.services import resolve_contexto_ent
            from amigo.territory_resolver import TerritoryResolver
            from amigo.value_repository import ValueRepository

            home = resolve_contexto_ent(cve_ent)
            resolver = TerritoryResolver()
            ctx = resolver.resolve(home, None)
            ck = ctx.connection_key
            if not ck:
                raise LookupError("sin connection_key")
            vrepo = ValueRepository()
            all_ent = vrepo.get_all_entity_metrics(claves, connection_key=ck)
            nat_raw = vrepo.get_national_metrics(claves, connection_key=ck)
            est_raw = vrepo.get_entity_metrics(home, claves, connection_key=ck)

            def _proj(src: dict[str, Any]) -> dict[str, Any]:
                out: dict[str, Any] = {}
                for header, clave in pairs:
                    if clave in src and src[clave] is not None:
                        out[header] = src[clave]
                return out

            by_ent = {e: _proj(vals) for e, vals in all_ent.items()}
            return {
                "source": "amigo",
                "by_ent": by_ent,
                "nacional": _proj(nat_raw),
                "estatal": _proj(est_raw),
                "headers": headers,
                "cve_ent": home,
            }
        except Exception as exc:
            logger.warning("mold_fill nacional AMIGO falló, fallback atlas: %s", exc)

    # Fallback: valores ya vienen en _fetch_nat_rows — caller puede usar atlas.
    return {**empty, "source": "atlas_caller"}
