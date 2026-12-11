"""Resolución de columnas de plantilla Indicator Refresh (P3b).

Tras el cerrojazo, `tab_*` ya no viven en la BD operativa (GRO).
Las plantillas usan el catálogo como contrato; si existe LEGACY atlas,
se prefieren los nombres físicos reales de `tab_*`.
"""

from __future__ import annotations

import logging
import re
from typing import Any, List, Optional, Sequence, Tuple

from column_resolver import resolve_column
from tables import SCHEMA, T_TAB_MUNICIPAL, T_TAB_NACIONAL

logger = logging.getLogger("data_refresh.template_columns")

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


def resolve_template_metric_column(
    table: str, aliases: Sequence[str], col: str
) -> Tuple[str, bool]:
    """
    Retorna (resolved_column, in_database).
    in_database=True si hay columna en legacy tab_* o si el catálogo declara la métrica.
    """
    alias_list = [a for a in aliases if a]
    try:
        from database import get_legacy_atlas_db

        with get_legacy_atlas_db() as conn:
            resolved = resolve_column(conn, SCHEMA, table, alias_list or [col])
            if resolved:
                return str(resolved), True
    except Exception as exc:
        logger.debug("resolve legacy %s.%s: %s", table, col, exc)

    # Contrato catálogo (amigo_only / GRO sin tab_*): el nombre va a una columna de staging.
    for cand in [col, *alias_list]:
        name = (cand or "").strip().lower()
        if _IDENT_RE.match(name):
            return name, True
    slug = re.sub(r"[^a-z0-9]+", "_", (col or "").strip().lower()).strip("_")
    if _IDENT_RE.match(slug):
        return slug, True
    return "", False


def build_metric_entries(
    fields: Sequence[dict[str, Any]],
    *,
    source_table: str,
) -> List[dict[str, Any]]:
    """Arma lista metrics para plantilla municipal o nacional."""
    want = (source_table or "").strip().lower()
    out: List[dict[str, Any]] = []
    for f in fields:
        st = str(f.get("source_table") or "tab_municipal").lower()
        if want == "tab_municipal":
            if st not in ("tab_municipal", ""):
                continue
            table = T_TAB_MUNICIPAL
        else:
            if st != want:
                continue
            table = T_TAB_NACIONAL
        col = str(f.get("column") or f.get("key") or "").strip()
        if not col:
            continue
        aliases = [col] + list(f.get("column_aliases") or [])
        if f.get("key"):
            aliases.append(str(f["key"]))
        resolved, ok = resolve_template_metric_column(table, aliases, col)
        out.append(
            {
                "key": f.get("key") or col,
                "column": col,
                "resolved_column": resolved if ok else None,
                "aliases": aliases,
                "label": f.get("label") or col,
                "type": f.get("type") or "float",
                "in_database": ok,
            }
        )
    return out


def municipal_skeleton_rows(
    cve_ent: Optional[str] = None,
) -> Tuple[List[dict[str, Any]], List[dict[str, Any]]]:
    """Filas molde municipal: municipios CORE de la instancia + Nacional/Estatal."""
    from geography_context.services import resolve_contexto_ent

    ent = resolve_contexto_ent(cve_ent)
    mun_rows: List[dict[str, Any]] = []
    try:
        from amigo.core_repository import CoreRepository

        for r in CoreRepository().list_municipalities(ent):
            cve = str(r.get("cve_mun") or "").strip()
            nom = str(r.get("nomgeo") or r.get("nom") or "").strip()
            if cve:
                mun_rows.append({"cve": cve, "nom": nom})
    except Exception as exc:
        logger.warning("skeleton municipal CORE falló (ent=%s): %s", ent, exc)

    if not mun_rows:
        # Legacy atlas tab_municipal — solo instancia GRO por defecto (.env default_ent)
        try:
            from amigo.settings import get_amigo_settings
            from database import get_legacy_atlas_db

            settings = get_amigo_settings()
            src = (settings.get("indicators_data_source") or "legacy").strip().lower()
            default_raw = (settings.get("default_ent") or "").strip()
            default = default_raw.zfill(2)[-2:] if default_raw else ""
            if src != "legacy" or not default or ent != default:
                logger.debug(
                    "skeleton legacy omitido (ent=%s, default=%s, source=%s)",
                    ent,
                    default,
                    src,
                )
            else:
                with get_legacy_atlas_db() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            f"""
                            SELECT TRIM(BOTH FROM cve_mun::text) AS cve,
                                   TRIM(BOTH FROM nom_mun::text) AS nom
                              FROM "{SCHEMA}"."{T_TAB_MUNICIPAL}"
                             WHERE TRIM(BOTH FROM cve_mun::text) ~ '^[0-9]{{3}}$'
                               AND LOWER(TRIM(BOTH FROM COALESCE(nom_mun::text, '')))
                                   NOT IN ('nacional', 'estatal')
                             ORDER BY 1
                            """
                        )
                        mun_rows = list(cur.fetchall() or [])
        except Exception as exc2:
            logger.warning("skeleton municipal legacy falló: %s", exc2)

    special = [
        {"cve": "", "nom": "Nacional"},
        {"cve": "", "nom": "Estatal"},
    ]
    return mun_rows, special


def nacional_skeleton_rows() -> Tuple[List[dict[str, Any]], List[dict[str, Any]]]:
    """Filas molde nacional: 32 entidades CORE + Nacional."""
    ents: List[dict[str, Any]] = []
    try:
        from database import get_core_db

        with get_core_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT TRIM(cve_ent::text) AS ent,
                           TRIM(nomgeo::text) AS nom
                      FROM c_ent
                     WHERE TRIM(cve_ent::text) ~ '^[0-9]{2}$'
                       AND TRIM(cve_ent::text)::int BETWEEN 1 AND 32
                     ORDER BY 1
                    """
                )
                ents = [
                    {"ent": r.get("ent"), "nom": r.get("nom")}
                    for r in (cur.fetchall() or [])
                ]
    except Exception as exc:
        logger.warning("skeleton nacional CORE falló: %s", exc)
    special = [{"ent": "", "nom": "Nacional"}]
    return ents, special
