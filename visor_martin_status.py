"""Flags Martin para Visor Studio: reload vs restart según modo de publicación."""

from __future__ import annotations

from typing import Any, Dict, Optional


def _reload_hint_seconds() -> int:
    try:
        from amigo.martin.settings import martin_reload_interval

        raw = (martin_reload_interval() or "10s").strip().lower()
        if raw.endswith("s"):
            return max(5, int(float(raw[:-1] or 10)))
        if raw.endswith("m"):
            return max(5, int(float(raw[:-1] or 1) * 60))
    except Exception:
        pass
    return 10


def martin_publication_flags() -> Dict[str, Any]:
    try:
        from amigo.martin.settings import publication_mode, uses_tiles_hot_reload

        mode = publication_mode()
        hot = uses_tiles_hot_reload()
    except Exception:
        mode = "tiles"
        hot = True
    return {
        "publication_mode": mode,
        "uses_hot_reload": hot,
        "reload_interval_hint_s": _reload_hint_seconds(),
    }


def martin_status_from_wait(
    wait: Dict[str, Any],
    *,
    bootstrap: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Normaliza flags para API/UI.
    - tiles: pending_martin + needs_martin_reload (esperar reload_interval)
    - legacy_yaml: needs_martin_restart si la fuente no aparece
    """
    flags = martin_publication_flags()
    hot = bool(flags.get("uses_hot_reload"))
    in_martin = bool(wait.get("in_martin"))
    martin_ok = bool(wait.get("martin_available", True))
    timed_out = bool(wait.get("timed_out"))

    needs_martin_restart = False
    needs_martin_reload = False
    pending_martin = False

    if bootstrap:
        needs_martin_restart = bool(bootstrap.get("needs_martin_restart"))
        needs_martin_reload = bool(bootstrap.get("needs_martin_reload"))

    if hot:
        if bootstrap:
            needs_martin_restart = False
            if not in_martin and martin_ok:
                needs_martin_reload = needs_martin_reload or bool(
                    bootstrap.get("needs_martin_reload")
                )
        pending_martin = martin_ok and not in_martin
        if not martin_ok:
            needs_martin_restart = True
            pending_martin = False
            needs_martin_reload = False
    else:
        needs_martin_reload = False
        if not martin_ok:
            needs_martin_restart = True
        elif not in_martin:
            needs_martin_restart = True
            pending_martin = True

    if in_martin:
        pending_martin = False
        needs_martin_restart = False
        needs_martin_reload = False

    hint = int(flags.get("reload_interval_hint_s") or 10)
    if in_martin:
        message = "Capa disponible en el mapa."
    elif not martin_ok:
        message = "El servicio de mapa no está disponible. Espere unos segundos y compruebe de nuevo."
    elif hot:
        if timed_out:
            message = (
                f"La capa aún se está preparando para el mapa (~{hint} s por ciclo). "
                "Pulse Comprobar de nuevo."
            )
        else:
            message = (
                f"View tiles actualizada; el mapa recargará en ~{hint} s. "
                "Use Comprobar de nuevo si hace falta."
            )
    elif needs_martin_restart:
        message = "Reinicie martin_thematic: docker compose restart martin_thematic"
    else:
        message = "La capa aún se está preparando para el mapa."

    return {
        **wait,
        **flags,
        "in_martin": in_martin,
        "pending_martin": pending_martin,
        "needs_martin_restart": needs_martin_restart,
        "needs_martin_reload": needs_martin_reload,
        "message": message,
    }


def martin_status_from_publish_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Tras publish_resource / sync desde Studio."""
    bootstrap = result.get("bootstrap") if isinstance(result.get("bootstrap"), dict) else {}
    table = str(result.get("table") or bootstrap.get("published_table") or "")
    published = str(result.get("status") or "") == "PUBLISHED"
    wait: Dict[str, Any] = {
        "table": table,
        "in_martin": False,
        "martin_available": True,
        "timed_out": False,
        "waited_ms": 0,
        "attempts": 0,
    }
    if published:
        try:
            from visor_martin_ready import martin_has_table

            wait["in_martin"] = martin_has_table(table) if table else False
        except Exception:
            wait["in_martin"] = False
    return martin_status_from_wait(wait, bootstrap=bootstrap)
