"""Compatibilidad: Población delega al ranking municipal genérico."""

from __future__ import annotations

from typing import Any, Optional

from amigo.municipal_ranking_slice import (
    MUNICIPAL_RANKING_SPECS,
    build_municipal_ranking_amigo,
    compare_ranking_payloads,
    core_clave_for_legacy,
)


def build_poblacion_amigo_payload(
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    return build_municipal_ranking_amigo(
        "socio_poblacion", cve_mun, nom_mun, cve_ent=cve_ent
    )


def compare_poblacion_payloads(
    legacy: dict[str, Any],
    amigo: dict[str, Any],
) -> dict[str, Any]:
    sort_key = MUNICIPAL_RANKING_SPECS["socio_poblacion"]["sort_key"]
    return compare_ranking_payloads(legacy, amigo, sort_key=sort_key)


__all__ = [
    "build_poblacion_amigo_payload",
    "compare_poblacion_payloads",
    "core_clave_for_legacy",
]
