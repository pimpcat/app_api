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
            "core_only": self.core_only,
            "capabilities": self.capabilities,
        }

    @property
    def instance_db(self) -> Optional[str]:
        """Nombre de BD AMIGO-NN (None si solo hay marco CORE)."""
        return self.database_name

    @property
    def core_only(self) -> bool:
        """Territorio sin instancia estatal: marco nacional en AMIGO-00-CORE."""
        return not bool(self.connection_key)

    @property
    def capabilities(self) -> dict[str, bool]:
        """Qué plano de datos aplica. CORE siempre; instancia solo si hay AMIGO-NN."""
        has = bool(self.connection_key)
        return {
            "core_marco": True,
            "instance_geo": has,
            "instance_indicators": has,
        }

    def internal_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["instance_db"] = self.instance_db
        d["core_only"] = self.core_only
        d["capabilities"] = self.capabilities
        return d


def _norm_ent(cve_ent: str | None) -> str:
    return (cve_ent or "").strip().zfill(2)[-2:] if (cve_ent or "").strip() else ""


def _norm_mun(cve_mun: str | None) -> Optional[str]:
    raw = (cve_mun or "").strip()
    if not raw:
        return None
    return raw.zfill(3)[-3:]


def normalize_cve_ent(cve_ent: str | None = None, *, settings: dict | None = None) -> str:
    """
    CVE entidad sin tocar BD.

    - Si llega cve_ent → esa.
    - Modo estatal sin cve_ent → AMIGO_DEFAULT_ENT (obligatorio).
    - Modo nacional sin cve_ent → error (no hay fallback silencioso a 12).
    """
    from amigo.settings import get_amigo_settings

    cfg = settings if settings is not None else get_amigo_settings()
    ent = _norm_ent(cve_ent)
    if ent:
        return ent
    mode = (cfg.get("deployment_mode") or "estatal").strip().lower()
    if mode == "estatal":
        ent = _norm_ent(cfg.get("default_ent"))
        if ent:
            return ent
        raise TerritoryNotFoundError(
            "AMIGO_DEFAULT_ENT requerido en modo estatal"
        )
    raise TerritoryNotFoundError(
        "cve_ent requerido en modo nacional (no se usa AMIGO_DEFAULT_ENT)"
    )


class TerritoryResolver:
    """
    Encapsula sistema.resolver_territorio / resolver_instancia en CORE.

    Modo estatal: si no se pasa cve_ent, usa AMIGO_DEFAULT_ENT.
    """

    def __init__(self, manager=None) -> None:
        from amigo.settings import get_amigo_settings

        self._mgr = manager or get_connection_manager()
        self._settings = get_amigo_settings()

    def resolve_strict(
        self,
        cve_ent: str,
        cve_mun: str | None = None,
    ) -> TerritoryContext:
        """Como resolve, pero nunca usa AMIGO_DEFAULT_ENT."""
        ent = _norm_ent(cve_ent)
        if not ent:
            raise TerritoryNotFoundError(
                "cve_ent requerido; no se usa AMIGO_DEFAULT_ENT"
            )
        return self.resolve(ent, cve_mun)

    def resolve(
        self,
        cve_ent: str | None = None,
        cve_mun: str | None = None,
    ) -> TerritoryContext:
        ent = normalize_cve_ent(cve_ent, settings=self._settings)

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
        ent = normalize_cve_ent(cve_ent, settings=self._settings)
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
