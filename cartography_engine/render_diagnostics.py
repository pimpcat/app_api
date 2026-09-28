"""Diagnóstico por render (P15): etiquetas colocadas/omitidas y recuadro de ampliación.

Solo registra dentro de ``collect()`` (p. ej. el endpoint de preview); fuera no hace nada.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

_current: ContextVar[Optional[dict[str, Any]]] = ContextVar("carto_render_diag", default=None)
_scope: ContextVar[str] = ContextVar("carto_render_diag_scope", default="mapa")


@contextmanager
def collect() -> Iterator[dict[str, Any]]:
    data: dict[str, Any] = {"labels": [], "inset": None}
    token = _current.set(data)
    try:
        yield data
    finally:
        _current.reset(token)


@contextmanager
def scope(name: str) -> Iterator[None]:
    token = _scope.set(name)
    try:
        yield
    finally:
        _scope.reset(token)


def record_labels(counts: dict[str, list[int]], repeats: int) -> None:
    data = _current.get()
    if data is None:
        return
    data["labels"].append({"scope": _scope.get(), "counts": counts, "repeats": int(repeats)})


def record_inset(info: dict[str, Any]) -> None:
    data = _current.get()
    if data is not None:
        data["inset"] = info


def header_value(data: Optional[dict[str, Any]]) -> Optional[str]:
    if not data or (not data.get("labels") and not data.get("inset")):
        return None
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"))
