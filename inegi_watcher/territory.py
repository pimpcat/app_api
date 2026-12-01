"""Territorio del watcher: cve_ent + slug INEGI sin hardcodear entidad.

Orden de resolución:
1) Perfil (`cve_ent` / `slug`)
2) `AMIGO_DEFAULT_ENT` vía TerritoryResolver (modo estatal)
3) Nombre de entidad → slug URL INEGI (si el resolver responde)

El deploy actual (Guerrero) sigue funcionando porque el perfil o
AMIGO_DEFAULT_ENT aportan `12`; no se asume `12`/`guerrero` en el código.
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


def resolve_watcher_territory(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Devuelve {cve_ent, slug, entidad, instancia_clave, source}.
    No falla si TerritoryResolver no está disponible: usa solo el perfil.
    """
    profile = profile or {}
    cve = str(profile.get("cve_ent") or "").strip()
    slug = str(profile.get("slug") or "").strip().lower()
    entidad = None
    instancia_clave = None
    source = "profile"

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
                else:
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
