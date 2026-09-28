"""
Render metrics P4 — fases estables layers / labels / render / total.

No altera el pipeline: solo estructura lo que ya se medía con perf_counter + log.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

log = logging.getLogger("cartography_engine.metrics")

_LOCK = threading.Lock()
_RECENT: deque[dict[str, Any]] = deque(maxlen=40)


@dataclass
class RenderMetrics:
    product_key: str = ""
    template_id: str = ""
    format: str = "pdf"
    phases_ms: dict[str, float] = field(default_factory=dict)
    feature_count: int = 0
    label_count: int = 0
    output_bytes: int = 0
    ok: bool = True
    error: Optional[str] = None
    started_at: float = field(default_factory=time.time)

    def set_phase_seconds(self, name: str, seconds: float) -> None:
        self.phases_ms[str(name)] = round(float(seconds) * 1000.0, 2)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["total_ms"] = self.phases_ms.get("total")
        return d


def record_render(
    *,
    product_key: str,
    template_id: str = "",
    format: str = "pdf",
    layers_s: Optional[float] = None,
    labels_s: Optional[float] = None,
    render_s: Optional[float] = None,
    total_s: Optional[float] = None,
    feature_count: int = 0,
    label_count: int = 0,
    output_bytes: int = 0,
    ok: bool = True,
    error: Optional[str] = None,
    log_prefix: Optional[str] = None,
) -> dict[str, Any]:
    """Registra una corrida y opcionalmente emite el mismo estilo de log histórico."""
    m = RenderMetrics(
        product_key=str(product_key or ""),
        template_id=str(template_id or ""),
        format=str(format or "pdf"),
        feature_count=int(feature_count or 0),
        label_count=int(label_count or 0),
        output_bytes=int(output_bytes or 0),
        ok=bool(ok),
        error=error,
    )
    if layers_s is not None:
        m.set_phase_seconds("layers", layers_s)
    if labels_s is not None:
        m.set_phase_seconds("labels", labels_s)
    if render_s is not None:
        m.set_phase_seconds("render", render_s)
    if total_s is not None:
        m.set_phase_seconds("total", total_s)

    payload = m.to_dict()
    with _LOCK:
        _RECENT.appendleft(payload)

    if log_prefix:
        log.info(
            "%s: layers=%.1fs labels=%.1fs render=%.1fs total=%.1fs feats=%s labs=%s bytes=%s",
            log_prefix,
            layers_s or 0.0,
            labels_s or 0.0,
            render_s or 0.0,
            total_s or 0.0,
            feature_count,
            label_count,
            output_bytes,
        )
    return payload


def recent_renders(*, limit: int = 20) -> list[dict[str, Any]]:
    n = max(1, min(int(limit or 20), 40))
    with _LOCK:
        return list(_RECENT)[:n]


def metrics_public_payload() -> dict[str, Any]:
    recent = recent_renders(limit=20)
    by_product: dict[str, list[float]] = {}
    for row in recent:
        if not row.get("ok"):
            continue
        key = str(row.get("product_key") or "?")
        total = row.get("phases_ms", {}).get("total")
        if total is None:
            continue
        by_product.setdefault(key, []).append(float(total))
    averages = {
        k: round(sum(v) / len(v), 2) for k, v in sorted(by_product.items()) if v
    }
    return {
        "metrics_version": "1.0",
        "phases": ["layers", "labels", "render", "total"],
        "unit": "ms",
        "recent_count": len(recent),
        "avg_total_ms_by_product": averages,
        "recent": recent[:10],
    }
