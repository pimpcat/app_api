"""Motor de etiquetas v2 (P15): etiquetas a lo largo del trazo (vialidades + SIL).

Opt-in por plantilla (``"label_placement": {"engine": "v2"}``); sin la clave el
PDF sigue el motor v1 (``label_collision``) byte a byte.

- Huella real: ancho medido con la fuente ReportLab y rectángulo girado.
- Nunca fuerza: si no hay hueco libre, la etiqueta se omite.
- Con ``_line``: candidatos sobre el trazo; solo si el texto cabe en un tramo
  casi recto (ángulo local), y repetición espaciada en calles largas.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Optional, Sequence

from reportlab.pdfbase.pdfmetrics import stringWidth
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.geometry import box as shapely_box
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring

from cartography_engine.label_collision import PlacedLabel
from cartography_engine.layouts import Box
from cartography_engine.render_diagnostics import record_labels
from cartography_engine.renderers import world_to_page

log = logging.getLogger(__name__)

ENGINE_V1 = "v1"
ENGINE_V2 = "v2"
LABEL_ENGINES = (ENGINE_V1, ENGINE_V2)

REPEAT_DISTANCE_PT = 170.0  # ~6 cm entre repeticiones del mismo nombre
MAX_REPEATS = 3
MIN_FONT_PT = 3.8
_POSITIONS = (0.5, 0.38, 0.62, 0.26, 0.74, 0.14, 0.86, 0.03, 0.97)
_EJES_IDS = ("ejes", "eje", "vialidades")


def label_engine_from_template(template: Optional[dict[str, Any]]) -> str:
    raw = (template or {}).get("label_placement")
    engine = raw.get("engine") if isinstance(raw, dict) else raw
    return ENGINE_V2 if str(engine or "").strip().lower() == ENGINE_V2 else ENGINE_V1


def _font_name(bold: bool, italic: bool) -> str:
    if bold and italic:
        return "Helvetica-BoldOblique"
    if italic:
        return "Helvetica-Oblique"
    if bold:
        return "Helvetica-Bold"
    return "Helvetica"


def measure_text(text: str, font_size: float, *, bold: bool = False, italic: bool = False) -> tuple[float, float]:
    lines = str(text or "").split("\n") or [""]
    font = _font_name(bold, italic)
    w = max((stringWidth(ln, font, font_size) for ln in lines), default=0.0)
    h = font_size * 1.15 * max(1, len(lines))
    return max(1.0, w), h


def _norm_angle(deg: float) -> float:
    if deg > 90.0:
        deg -= 180.0
    elif deg <= -90.0:
        deg += 180.0
    return deg


def _rect_corners(cx: float, cy: float, w: float, h: float, angle: float) -> list[tuple[float, float]]:
    rad = math.radians(angle)
    ux, uy = math.cos(rad), math.sin(rad)
    vx, vy = -uy, ux
    hw, hh = w / 2.0, h / 2.0
    return [
        (cx - ux * hw - vx * hh, cy - uy * hw - vy * hh),
        (cx + ux * hw - vx * hh, cy + uy * hw - vy * hh),
        (cx + ux * hw + vx * hh, cy + uy * hw + vy * hh),
        (cx - ux * hw + vx * hh, cy - uy * hw + vy * hh),
    ]


def oriented_footprint(cx: float, cy: float, w: float, h: float, angle: float) -> Polygon:
    return Polygon(_rect_corners(cx, cy, w, h, angle))


class _Occupancy:
    """Huellas ocupadas en página con rejilla uniforme (consulta rápida)."""

    def __init__(self, cell: float = 36.0) -> None:
        self.cell = float(cell)
        self.items: list[BaseGeometry] = []
        self.grid: dict[tuple[int, int], list[int]] = {}

    def _cells(self, bounds: tuple[float, float, float, float]) -> Iterable[tuple[int, int]]:
        x0, y0, x1, y1 = bounds
        c = self.cell
        for i in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for j in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                yield (i, j)

    def add(self, geom: BaseGeometry) -> None:
        idx = len(self.items)
        self.items.append(geom)
        for cell in self._cells(geom.bounds):
            self.grid.setdefault(cell, []).append(idx)

    def hits(self, geom: BaseGeometry) -> bool:
        seen: set[int] = set()
        gx0, gy0, gx1, gy1 = geom.bounds
        for cell in self._cells(geom.bounds):
            for idx in self.grid.get(cell, ()):
                if idx in seen:
                    continue
                seen.add(idx)
                other = self.items[idx]
                ox0, oy0, ox1, oy1 = other.bounds
                if ox1 < gx0 or gx1 < ox0 or oy1 < gy0 or gy1 < oy0:
                    continue
                if geom.intersects(other):
                    return True
        return False


@dataclass
class _AlongItem:
    text: str
    layer_id: str
    fs: float
    tw: float
    th: float
    bold: bool
    italic: bool
    underline: bool
    color: str
    off_mult: float
    tier: int
    anchor: Optional[tuple[float, float]]
    angle: float
    parts: list[LineString] = field(default_factory=list)
    variants: list[tuple[str, float]] = field(default_factory=list)

    def sized(self, text: str, fs: float) -> "_AlongItem":
        tw, th = measure_text(text, fs, bold=self.bold, italic=self.italic)
        return replace(self, text=text, fs=fs, tw=tw, th=th)

    @property
    def page_length(self) -> float:
        return sum(p.length for p in self.parts)


def _page_parts(line: Any, bounds: tuple[float, float, float, float], frame: Box, margin: float) -> list[LineString]:
    if line is None or getattr(line, "is_empty", True):
        return []
    if isinstance(line, LineString):
        src = [line]
    elif isinstance(line, MultiLineString):
        src = list(line.geoms)
    else:
        src = [g for g in getattr(line, "geoms", []) if isinstance(g, LineString)]
    clip = shapely_box(frame.x + margin, frame.y + margin, frame.x2 - margin, frame.y2 - margin)
    out: list[LineString] = []
    for part in src:
        coords = [world_to_page(x, y, bounds, frame) for x, y, *_ in part.coords]
        if len(coords) < 2:
            continue
        pl = LineString(coords)
        if pl.length <= 0:
            continue
        cut = pl.intersection(clip)
        if cut.is_empty:
            continue
        if isinstance(cut, LineString):
            out.append(cut)
        else:
            out.extend(g for g in getattr(cut, "geoms", []) if isinstance(g, LineString) and g.length > 0)
    return sorted(out, key=lambda g: g.length, reverse=True)


def _fit_on_line(part: LineString, d: float, need: float, fs: float) -> Optional[tuple[float, float, float]]:
    """Centro y ángulo si el texto (largo ``need``) cabe en un tramo casi recto."""
    d0, d1 = d - need / 2.0, d + need / 2.0
    if d0 < 0 or d1 > part.length:
        return None
    seg = substring(part, d0, d1)
    pts = list(seg.coords)
    if len(pts) < 2:
        return None
    (x0, y0), (x1, y1) = pts[0][:2], pts[-1][:2]
    dx, dy = x1 - x0, y1 - y0
    chord = math.hypot(dx, dy)
    if chord < need * 0.9:
        return None
    tol = max(1.0, fs * 0.85)
    for px, py, *_ in pts[1:-1]:
        if abs((px - x0) * dy - (py - y0) * dx) / chord > tol:
            return None
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0, _norm_angle(math.degrees(math.atan2(dy, dx)))


def _inside(corners: Sequence[tuple[float, float]], frame: Box, margin: float) -> bool:
    return all(
        frame.x + margin <= x <= frame.x2 - margin and frame.y + margin <= y <= frame.y2 - margin
        for x, y in corners
    )


def _offset_mult(layer_id: str, explicit: Any) -> float:
    from cartography_engine.pdf import _along_label_offset_mult

    return _along_label_offset_mult(layer_id, explicit)


def _build_item(lab: dict[str, Any], *, bounds, frame: Box, default_fs: float, margin: float) -> Optional[_AlongItem]:
    text = str(lab.get("text") or "").strip()[:48]
    if not text:
        return None
    lid = str(lab.get("layer_id") or "")
    try:
        fs = float(lab.get("size") or 0) or default_fs
    except (TypeError, ValueError):
        fs = default_fs
    bold = bool(lab.get("bold", False))
    italic = bool(lab.get("italic", False))
    tw, th = measure_text(text, fs, bold=bold, italic=italic)
    try:
        angle = float(lab.get("angle") or 0.0)
    except (TypeError, ValueError):
        angle = 0.0
    anchor = None
    geom = lab.get("geometry")
    if geom is not None and not getattr(geom, "is_empty", True):
        try:
            pt = geom if geom.geom_type == "Point" else geom.representative_point()
            anchor = world_to_page(float(pt.x), float(pt.y), bounds, frame)
        except Exception:
            anchor = None
    parts = _page_parts(lab.get("_line"), bounds, frame, margin)
    if lid == "sil_carretera":
        tier = 0
    elif lid.startswith("sil_"):
        tier = 1
    elif "NINGUNO" in text.upper():
        tier = 3
    else:
        tier = 2
    variants = _text_variants(lab, text, fs) if lid in _EJES_IDS else [(text, fs)]
    return _AlongItem(
        text=text,
        layer_id=lid,
        fs=fs,
        tw=tw,
        th=th,
        bold=bold,
        italic=italic,
        underline=bool(lab.get("underline", False)),
        color=str(lab.get("color") or "#1a1a1a"),
        off_mult=_offset_mult(lid, lab.get("offset")),
        tier=tier,
        anchor=anchor,
        angle=angle,
        parts=parts,
        variants=variants,
    )


def _text_variants(lab: dict[str, Any], text: str, fs: float) -> list[tuple[str, float]]:
    """Cascada de vialidad: completo → completo chico → nombre sin clave → nombre chico."""
    sizes = [fs] + ([MIN_FONT_PT] if fs > MIN_FONT_PT + 0.05 else [])
    texts = [text]
    if "NINGUNO" not in text.upper():
        name = str(lab.get("nomvial") or "").strip() or re.sub(r"\s*\(\d+\)\s*$", "", text)
        if name and name != text and "NINGUNO" not in name.upper():
            texts.append(name[:48])
    return [(t, s) for t in texts for s in sizes]


def _candidate_poses(item: _AlongItem, need: float) -> Iterable[tuple[float, float, float, int, float]]:
    """(cx, cy, angle, part_index, d) sobre el trazo; sin ``_line`` desliza en el ancla."""
    if item.parts:
        for pi, part in enumerate(item.parts[:3]):
            span = part.length - need
            if span < 0:
                continue
            for f in _POSITIONS:
                d = need / 2.0 + f * span
                pose = _fit_on_line(part, d, need, item.fs)
                if pose is not None:
                    yield pose[0], pose[1], pose[2], pi, d
        return
    if item.anchor is None:
        return
    ax, ay = item.anchor
    rad = math.radians(item.angle)
    ux, uy = math.cos(rad), math.sin(rad)
    for dist in (0.0, 5.0, -5.0, 10.0, -10.0, 16.0, -16.0, 24.0, -24.0):
        yield ax + ux * dist, ay + uy * dist, item.angle, -1, 0.0


def place_along_labels_v2(
    groups: Sequence[tuple[Sequence[dict[str, Any]], float, int]],
    *,
    bounds: tuple[float, float, float, float],
    frame: Box,
    obstacles: Optional[Sequence[tuple[float, float, float, float]]] = None,
    padding: float = 0.6,
    margin: float = 1.5,
    repeat_distance: float = REPEAT_DISTANCE_PT,
) -> list[PlacedLabel]:
    """``groups``: [(labels, font_size_default, max_labels)] en orden (SIL, ejes)."""
    occ = _Occupancy()
    for ob in obstacles or ():
        x, y, w, h = ob
        occ.add(shapely_box(x, y, x + w, y + h))

    placed: list[PlacedLabel] = []
    total = dropped = repeats = 0
    counts: dict[str, list[int]] = {}
    repeat_queue: list[tuple[_AlongItem, int, float]] = []

    def _try(item: _AlongItem, cx: float, cy: float, angle: float) -> Optional[PlacedLabel]:
        if item.off_mult > 0.05:
            rad = math.radians(angle + 90.0)
            cx += math.cos(rad) * item.fs * item.off_mult
            cy += math.sin(rad) * item.fs * item.off_mult
        corners = _rect_corners(cx, cy, item.tw, item.th, angle)
        if not _inside(corners, frame, margin):
            return None
        probe = oriented_footprint(cx, cy, item.tw + 2 * padding, item.th + 2 * padding, angle)
        if occ.hits(probe):
            return None
        occ.add(Polygon(corners))
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        return PlacedLabel(
            text=item.text,
            x=cx - w / 2.0,
            y=cy - h / 2.0,
            width=w,
            height=h,
            layer_id=item.layer_id,
            color=item.color,
            bold=item.bold,
            italic=item.italic,
            underline=item.underline,
            font_size=item.fs,
            style="along",
            angle=float(angle),
            offset=0.0,
        )

    for labels, default_fs, cap in groups:
        items = [
            it
            for it in (
                _build_item(lab, bounds=bounds, frame=frame, default_fs=default_fs, margin=margin)
                for lab in labels or ()
            )
            if it is not None
        ]
        items.sort(key=lambda it: (it.tier, -it.page_length, len(it.text)))
        n_group = 0
        for item in items:
            total += 1
            kind = "calles" if item.layer_id in _EJES_IDS else "sil"
            tally = counts.setdefault(kind, [0, 0])
            tally[1] += 1
            if n_group >= cap:
                dropped += 1
                continue
            done = None
            for text, fs in item.variants or [(item.text, item.fs)]:
                variant = item if (text, fs) == (item.text, item.fs) else item.sized(text, fs)
                need = variant.tw + variant.fs * 0.7
                for cx, cy, ang, pi, d in _candidate_poses(variant, need):
                    done = _try(variant, cx, cy, ang)
                    if done is not None:
                        if pi >= 0 and variant.layer_id in _EJES_IDS:
                            repeat_queue.append((variant, pi, d))
                        break
                if done is not None:
                    break
            if done is None:
                dropped += 1
                continue
            placed.append(done)
            tally[0] += 1
            n_group += 1

    for item, pi, d_first in repeat_queue:
        part = item.parts[pi]
        if part.length < repeat_distance * 2.0:
            continue
        need = item.tw + item.fs * 0.7
        used = [d_first]
        steps = int(part.length // repeat_distance) + 1
        for k in range(1, steps + 1):
            if len(used) >= MAX_REPEATS:
                break
            for d in (d_first + k * repeat_distance, d_first - k * repeat_distance):
                if len(used) >= MAX_REPEATS:
                    break
                if any(abs(d - u) < repeat_distance * 0.8 for u in used):
                    continue
                pose = _fit_on_line(part, d, need, item.fs)
                if pose is None:
                    continue
                done = _try(item, pose[0], pose[1], pose[2])
                if done is not None:
                    placed.append(done)
                    used.append(d)
                    repeats += 1

    log.info(
        "label_placement v2: along colocadas=%s omitidas=%s (de %s)",
        total - dropped,
        dropped,
        total,
    )
    record_labels(counts, repeats)
    return placed
