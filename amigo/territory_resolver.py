"""TerritoryResolver — territorio → instancia (nunca métrica → BD)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

from amigo.connection_manager import AmigoConnectionError, get_connection_manager


class TerritoryNotFoundError(LookupError):
    """Territorio inválido o sin instancia registrada."""


@dataclass(frozen=True)
class TerritoryContext:
    """Contexto territorial resuelto (uso interno backend)."""

    scope: str
    cve_ent: str
    entidad: Optional[str]
    cve_mun: Optional[str]
    municipio: Optional[str]
    instancia_id: Optional[int]
    instancia_clave: Optional[str]
    database_name: Optional[str]
    connection_key: Optional[str]
    modo: Optional[str]
    estado: Optional[str]

    def public_dict(self) -> dict[str, Any]:
        """Payload seguro para API (sin database_name / connection_key)."""
        return {
            "scope": self.scope,
            "cve_ent": self.cve_ent,
            "entidad": self.entidad,
            "cve_mun": self.cve_mun,
            "municipio": self.municipio,
            "instancia_clave": self.instancia_clave,
            "modo": self.modo,
            "estado": self.estado,
            "has_instance": bool(self.connection_key),
        }

    def internal_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm_ent(cve_ent: str | None) -> str:
    return (cve_ent or "").strip().zfill(2)[-2:] if (cve_ent or "").strip() else ""


def _norm_mun(cve_mun: str | None) -> Optional[str]:
    raw = (cve_mun or "").strip()
    if not raw:
        return None
    return raw.zfill(3)[-3:]


class TerritoryResolver:
    """
    Encapsula sistema.resolver_territorio / resolver_instancia en CORE.

    Modo estatal: si no se pasa cve_ent, usa AMIGO_DEFAULT_ENT.
    """

    def __init__(self, manager=None) -> None:
        from amigo.settings import get_amigo_settings

        self._mgr = manager or get_connection_manager()
        self._settings = get_amigo_settings()

    def resolve(
        self,
        cve_ent: str | None = None,
        cve_mun: str | None = None,
    ) -> TerritoryContext:
        mode = self._settings.get("deployment_mode") or "estatal"
        ent = _norm_ent(cve_ent)
        if not ent and mode == "estatal":
            ent = _norm_ent(self._settings.get("default_ent"))
        if not ent:
            raise TerritoryNotFoundError(
                "cve_ent requerido (modo nacional) o configure AMIGO_DEFAULT_ENT"
            )

        mun = _norm_mun(cve_mun)

        try:
            with self._mgr.core_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT * FROM sistema.resolver_territorio(%s, %s)",
                        (ent, mun),
                    )
                    row = cur.fetchone()
        except AmigoConnectionError:
            raise
        except Exception as exc:
            raise AmigoConnectionError(
                f"Fallo resolver_territorio({ent!r}, {mun!r}): {exc}"
            ) from exc

        if not row:
            raise TerritoryNotFoundError(
                f"Territorio no resuelto o sin instancia: ent={ent} mun={mun or ''}"
            )

        return TerritoryContext(
            scope=(row.get("scope") or "").strip(),
            cve_ent=(row.get("cve_ent") or ent).strip(),
            entidad=(row.get("entidad") or None),
            cve_mun=(row.get("cve_mun") or None) or None,
            municipio=(row.get("municipio") or None),
            instancia_id=row.get("instancia_id"),
            instancia_clave=(row.get("instancia_clave") or row.get("clave") or None),
            database_name=(row.get("database_name") or None),
            connection_key=(row.get("connection_key") or None),
            modo=(row.get("modo") or None),
            estado=(row.get("estado") or None),
        )

    def resolve_instance(self, cve_ent: str | None = None) -> dict[str, Any]:
        ent = _norm_ent(cve_ent) or _norm_ent(self._settings.get("default_ent"))
        if not ent:
            raise TerritoryNotFoundError("cve_ent requerido")
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM sistema.resolver_instancia(%s)",
                    (ent,),
                )
                row = cur.fetchone()
        if not row:
            raise TerritoryNotFoundError(f"Sin instancia para entidad {ent}")
        return dict(row)
