"""Instancia AMIGO de la petición admin (JWT), sin if cve_ent en cada Studio."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator, Optional

_instance_key: ContextVar[Optional[str]] = ContextVar("amigo_instance_key", default=None)


def get_instance_key() -> Optional[str]:
    key = (_instance_key.get() or "").strip()
    return key or None


def set_instance_key(key: Optional[str]) -> Token:
    val = (key or "").strip() or None
    return _instance_key.set(val)


def reset_instance_key(token: Token) -> None:
    _instance_key.reset(token)


@contextmanager
def instance_scope(key: Optional[str]) -> Iterator[None]:
    tok = set_instance_key(key)
    try:
        yield
    finally:
        reset_instance_key(tok)
