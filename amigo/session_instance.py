"""Instancia AMIGO de la petición admin (JWT), sin if cve_ent en cada Studio."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator, Optional

_instance_key: ContextVar[Optional[str]] = ContextVar("amigo_instance_key", default=None)

# AMIGO-17-MOR, amigo_17_mor, AMIGO-12-GRO
_KEY_ENT_RE = re.compile(r"(?:^|[-_])(\d{1,2})(?=[-_]|$)", re.IGNORECASE)


def ent_from_connection_key(ck: Optional[str]) -> str:
    """Entidad 01–32 embebida en connection_key. Vacío si no hay (p. ej. CORE)."""
    raw = (ck or "").strip()
    if not raw:
        return ""
    for m in _KEY_ENT_RE.finditer(raw):
        n = int(m.group(1))
        if 1 <= n <= 32:
            return str(n).zfill(2)
    return ""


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
