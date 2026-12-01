"""Contexto de fuente activa (source_id) para el watcher multi-perfil."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator, Optional

DEFAULT_SOURCE_ID = "marco_geoestadistico"

_source_id: ContextVar[str] = ContextVar(
    "inegi_watcher_source_id", default=DEFAULT_SOURCE_ID
)


def get_source_id() -> str:
    return _source_id.get() or DEFAULT_SOURCE_ID


def set_source_id(source_id: str) -> Token:
    from inegi_watcher.sources import normalize_source_id

    return _source_id.set(normalize_source_id(source_id))


@contextmanager
def source_context(source_id: Optional[str] = None) -> Iterator[str]:
    """Activa un source_id para el hilo/async actual (y lo restaura al salir)."""
    sid = source_id or DEFAULT_SOURCE_ID
    token = set_source_id(sid)
    try:
        yield get_source_id()
    finally:
        _source_id.reset(token)
