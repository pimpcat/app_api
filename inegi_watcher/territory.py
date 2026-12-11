"""Territorio del watcher: cve_ent + slug INEGI sin hardcodear entidad.

Orden de resolución:
1) Instancia AMIGO de la sesión (connection_key → entidad). Si el perfil trae
   otra entidad → TerritoryMismatchError (nunca se cruzan datos entre estados).
2) Perfil (`cve_ent` / `slug`) — solo sin sesión (scheduler, CLI).
3) `AMIGO_DEFAULT_ENT` vía TerritoryResolver (modo estatal)
4) Nombre de entidad → slug URL INEGI (si el resolver responde)
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Optional


def _slugify_entidad(name: str) -> str:
    """'Guerrero' → 'guerrero'; 'México' → 'mexico' (patrón URL ZIP INEGI)."""
    raw = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(ch for ch in raw if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9]+", "", ascii_only.lower())
    return s


class TerritoryMismatchError(ValueError):
    """El perfil del watcher apunta a otra entidad que la instancia de la sesión."""

    code = "TERRITORY_MISMATCH"


def session_instance_ent() -> str:
    try:
        from amigo.session_instance import ent_from_connection_key, get_instance_key

        return ent_from_connection_key(get_instance_key())
    except Exception:
        return ""


def resolve_watcher_territory(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Devuelve {cve_ent, slug, entidad, instancia_clave, source}.
    No falla si TerritoryResolver no está disponible: usa solo el perfil.
    Lanza TerritoryMismatchError si perfil y sesión discrepan.
    """
    profile = profile or {}
    cve = str(profile.get("cve_ent") or "").strip()
    slug = str(profile.get("slug") or "").strip().lower()
    entidad = None
    instancia_clave = None
    source = "profile"

    sess_ent = session_instance_ent()
    if sess_ent:
        if cve and cve.zfill(2)[-2:] != sess_ent:
            raise TerritoryMismatchError(
                f"TERRITORY_MISMATCH: el perfil del watcher «{profile.get('source_id') or '?'}» "
                f"tiene cve_ent={cve.zfill(2)[-2:]} pero la sesión es de la entidad {sess_ent}."
            )
        if not cve:
            cve = sess_ent
            slug = ""
            source = "session_instance"

    if not cve:
        try:
            from amigo.territory_resolver import normalize_cve_ent

            cve = normalize_cve_ent(None)
            source = "amigo_default_ent"
        except Exception:
            cve = ""

    if cve:
        cve = cve.zfill(2)[-2:]

    if cve and (not slug or not entidad):
        try:
            from amigo.territory_resolver import TerritoryResolver

            ctx = TerritoryResolver().resolve(cve)
            entidad = ctx.entidad
            instancia_clave = ctx.instancia_clave
            if not slug and entidad:
                slug = _slugify_entidad(entidad)
                if source == "profile":
                    source = "profile+territory_resolver"
                elif source == "amigo_default_ent":
                    source = "territory_resolver"
        except Exception:
            pass

    return {
        "cve_ent": cve or None,
        "slug": slug or None,
        "entidad": entidad,
        "instancia_clave": instancia_clave,
        "source": source,
    }


def default_watcher_cve_ent() -> str:
    """Entidad de la sesión o AMIGO_DEFAULT_ENT. Nunca asume una entidad fija."""
    cve = session_instance_ent()
    if not cve:
        try:
            from amigo.territory_resolver import normalize_cve_ent

            cve = normalize_cve_ent(None) or ""
        except Exception:
            cve = ""
    cve = str(cve or "").strip()
    if not cve:
        raise ValueError(
            "Falta cve_ent: sin instancia AMIGO en la sesión ni AMIGO_DEFAULT_ENT."
        )
    return cve.zfill(2)[-2:]


def require_territory(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Como resolve_watcher_territory, pero exige cve_ent y slug."""
    t = resolve_watcher_territory(profile)
    if not t.get("cve_ent"):
        raise ValueError(
            "Falta cve_ent en el perfil del watcher y no hay AMIGO_DEFAULT_ENT."
        )
    if not t.get("slug"):
        raise ValueError(
            f"Falta slug INEGI para cve_ent={t['cve_ent']} "
            "(defínalo en el perfil o registre el nombre de entidad en CORE)."
        )
    return t
