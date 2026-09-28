"""P15 paso 3 — recuadro de ampliación de la localidad (planos con mucho espacio libre).

Opt-in por plantilla: ``layout.inset = {"enabled": true, "min_magnification": 1.8,
"max_magnification": 4.0}``. Solo aparece si hay un hueco libre del marco donde la
localidad se vea al menos ``min_magnification`` veces más grande.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from reportlab.lib.colors import HexColor, white
from shapely.geometry import Point
from shapely.geometry import box as shapely_box
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

from cartography_engine.layouts import Box
from cartography_engine.render_diagnostics import record_inset
from cartography_engine.renderers import compute_map_scale, world_to_page

log = logging.getLogger(__name__)

DEFAULT_MIN_MAG = 1.8
DEFAULT_MAX_MAG = 4.0
FOCUS_PAD = 0.08
GRID_CELLS = 90  # celdas sobre el lado largo del marco
CAPTION_BAND = 10.0  # pt: banda superior con «AMPLIACIÓN … 1:N»
INSET_GAP = 4.0  # pt entre el recuadro y el borde del hueco
_MAIN_SUPPRESSED = ("ejes", "manzanas", "manzana")


@dataclass(frozen=True)
class InsetPlan:
    box: Box
    map_box: Box
    bounds: tuple[float, float, float, float]
    magnification: float
    scale: float


def inset_options(template: Optional[dict[str, Any]]) -> Optional[dict[str, float]]:
    layout = (template or {}).get("layout")
    raw = layout.get("inset") if isinstance(layout, dict) else None
    if not isinstance(raw, dict) or raw.get("enabled") is not True:
        return None

    def _num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            val = float(raw.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(hi, max(lo, val))

    lo = _num("min_magnification", DEFAULT_MIN_MAG, 1.2, 10.0)
    hi = _num("max_magnification", DEFAULT_MAX_MAG, 1.2, 12.0)
    return {"min_magnification": lo, "max_magnification": max(lo, hi)}


def street_core(
    streets: Optional[BaseGeometry],
    clip: Optional[BaseGeometry] = None,
    *,
    samples: int = 1200,
    trim: float = 0.03,
) -> Optional[BaseGeometry]:
    """Caja del núcleo de calles (cuantiles del recorrido) dentro de ``clip``."""
    if streets is None or getattr(streets, "is_empty", True):
        return None
    geom = streets
    if clip is not None and not getattr(clip, "is_empty", True):
        try:
            geom = streets.intersection(shapely_box(*clip.bounds))
        except Exception:
            geom = streets
    length = float(getattr(geom, "length", 0.0) or 0.0)
    if length <= 0:
        return None
    parts = list(getattr(geom, "geoms", [geom]))
    xs: list[float] = []
    ys: list[float] = []
    step = length / float(samples)
    for part in parts:
        plen = float(getattr(part, "length", 0.0) or 0.0)
        if plen <= 0:
            continue
        n = max(2, int(plen / step) + 1)
        for k in range(n):
            pt = part.interpolate(plen * k / (n - 1))
            xs.append(pt.x)
            ys.append(pt.y)
    if len(xs) < 4:
        return None
    xs.sort()
    ys.sort()
    lo = int(len(xs) * trim)
    hi = max(lo + 1, int(len(xs) * (1.0 - trim)) - 1)
    return shapely_box(xs[lo], ys[lo], xs[hi], ys[hi])


def focus_bounds(focus: BaseGeometry, pad: float = FOCUS_PAD) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = focus.bounds
    dx = max(maxx - minx, 1.0)
    dy = max(maxy - miny, 1.0)
    return minx - dx * pad, miny - dy * pad, maxx + dx * pad, maxy + dy * pad


def _ink_geometry(layer: Any) -> Optional[BaseGeometry]:
    """Lo que realmente se pinta: sin relleno → solo contorno; ``draw: false`` → nada."""
    geom = getattr(layer, "geometry", None)
    defn = getattr(layer, "definition", None)
    if geom is None or getattr(geom, "is_empty", True):
        return None
    if defn is not None and not getattr(defn, "draw", True):
        return None
    if "Polygon" not in str(getattr(geom, "geom_type", "")):
        return geom
    sym = getattr(defn, "symbol", None)
    if not hasattr(sym, "fill_color"):
        return geom.boundary
    try:
        opacity = float(getattr(sym, "fill_opacity", 1.0))
    except (TypeError, ValueError):
        opacity = 1.0
    return geom.boundary if opacity <= 0.05 else geom


def _page_scale(bounds: tuple[float, float, float, float], frame: Box) -> tuple[float, float, float]:
    minx, miny, maxx, maxy = bounds
    dx = max(maxx - minx, 1e-9)
    dy = max(maxy - miny, 1e-9)
    s = min(frame.width / dx, frame.height / dy)
    ox = frame.x + (frame.width - dx * s) / 2.0
    oy = frame.y + (frame.height - dy * s) / 2.0
    return s, ox, oy


def _occupied_grid(
    *,
    bounds: tuple[float, float, float, float],
    frame: Box,
    geoms: Sequence[BaseGeometry],
    page_points: Sequence[tuple[float, float]],
    page_boxes: Sequence[tuple[float, float, float, float]],
) -> tuple[list[list[bool]], float, int, int]:
    cell = max(frame.width, frame.height) / float(GRID_CELLS)
    nx = max(1, int(frame.width // cell))
    ny = max(1, int(frame.height // cell))
    s, ox, oy = _page_scale(bounds, frame)
    minx, miny = bounds[0], bounds[1]

    def _world_box(i: int, j: int):
        px0, py0 = frame.x + i * cell, frame.y + j * cell
        return shapely_box(
            minx + (px0 - ox) / s,
            miny + (py0 - oy) / s,
            minx + (px0 + cell - ox) / s,
            miny + (py0 + cell - oy) / s,
        )

    occ = [[False] * ny for _ in range(nx)]
    preps = [(g.bounds, prep(g)) for g in geoms if g is not None and not g.is_empty]
    for i in range(nx):
        for j in range(ny):
            wb = _world_box(i, j)
            bx0, by0, bx1, by1 = wb.bounds
            for (gx0, gy0, gx1, gy1), pg in preps:
                if gx1 < bx0 or bx1 < gx0 or gy1 < by0 or by1 < gy0:
                    continue
                if pg.intersects(wb):
                    occ[i][j] = True
                    break

    def _mark(px: float, py: float) -> None:
        i = int((px - frame.x) // cell)
        j = int((py - frame.y) // cell)
        if 0 <= i < nx and 0 <= j < ny:
            occ[i][j] = True

    for px, py in page_points:
        _mark(px, py)
    for x0, y0, x1, y1 in page_boxes:
        i0 = int((x0 - frame.x) // cell)
        i1 = int((x1 - frame.x) // cell)
        j0 = int((y0 - frame.y) // cell)
        j1 = int((y1 - frame.y) // cell)
        for i in range(max(0, i0), min(nx - 1, i1) + 1):
            for j in range(max(0, j0), min(ny - 1, j1) + 1):
                occ[i][j] = True

    dil = [row[:] for row in occ]
    for i in range(nx):
        for j in range(ny):
            if occ[i][j]:
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        a, b = i + di, j + dj
                        if 0 <= a < nx and 0 <= b < ny:
                            dil[a][b] = True
    return dil, cell, nx, ny


def plan_locality_inset(
    *,
    focus: Optional[BaseGeometry],
    layers: Sequence[Any],
    labels: Sequence[dict[str, Any]],
    bounds: tuple[float, float, float, float],
    frame: Box,
    options: dict[str, float],
) -> Optional[InsetPlan]:
    if focus is None or getattr(focus, "is_empty", True):
        return None
    fb = focus_bounds(focus)
    fdx, fdy = fb[2] - fb[0], fb[3] - fb[1]
    s_main, _, _ = _page_scale(bounds, frame)

    geoms = [_ink_geometry(ld) for ld in layers or ()]
    geoms.append(shapely_box(*fb))
    points: list[tuple[float, float]] = []
    for lab in labels or ():
        lid = str(lab.get("layer_id") or "")
        if lid in _MAIN_SUPPRESSED:
            continue
        g = lab.get("geometry")
        if g is None or getattr(g, "is_empty", True):
            continue
        try:
            pt = g if isinstance(g, Point) else g.representative_point()
        except Exception:
            continue
        points.append(world_to_page(float(pt.x), float(pt.y), bounds, frame))

    grid, cell, nx, ny = _occupied_grid(
        bounds=bounds, frame=frame, geoms=geoms, page_points=points, page_boxes=()
    )

    run = [[0] * ny for _ in range(nx)]
    for j in range(ny):
        acc = 0
        for i in range(nx - 1, -1, -1):
            acc = 0 if grid[i][j] else acc + 1
            run[i][j] = acc

    best: Optional[tuple[float, int, int, int, int]] = None
    for i in range(nx):
        for j in range(ny):
            width = nx
            for h in range(1, ny - j + 1):
                width = min(width, run[i][j + h - 1])
                if width == 0:
                    break
                w_pt = width * cell - 2 * INSET_GAP
                h_pt = h * cell - 2 * INSET_GAP - CAPTION_BAND
                if w_pt <= 0 or h_pt <= 0:
                    continue
                s = min(w_pt / fdx, h_pt / fdy)
                if best is None or s > best[0]:
                    best = (s, i, j, width, h)
    if best is None:
        log.info("locality_inset: sin hueco libre en el marco → sin recuadro")
        record_inset({"drawn": False, "reason": "sin_hueco"})
        return None
    s, i, j, width, h = best
    mag = s / s_main
    if mag < options["min_magnification"]:
        log.info(
            "locality_inset: ampliación posible %.2fx (mínimo %.2fx) → sin recuadro",
            mag,
            options["min_magnification"],
        )
        record_inset(
            {
                "drawn": False,
                "reason": "ampliacion_baja",
                "possible": round(mag, 2),
                "min": options["min_magnification"],
            }
        )
        return None
    log.info(
        "locality_inset: ampliación posible %.2fx, usada %.2fx",
        mag,
        min(mag, options["max_magnification"]),
    )
    s = min(s, s_main * options["max_magnification"])
    mw, mh = fdx * s, fdy * s
    rx, ry = frame.x + i * cell, frame.y + j * cell
    rw, rh = width * cell, h * cell
    bw, bh = mw, mh + CAPTION_BAND
    bx = rx + (rw - bw) / 2.0
    by = ry + (rh - bh) / 2.0
    box = Box(bx, by, bw, bh)
    map_box = Box(bx, by, mw, mh)
    plan = InsetPlan(
        box=box,
        map_box=map_box,
        bounds=fb,
        magnification=s / s_main,
        scale=compute_map_scale(fb, map_box),
    )
    record_inset(
        {
            "drawn": True,
            "magnification": round(plan.magnification, 2),
            "possible": round(mag, 2),
            "scale": int(round(plan.scale or 0)),
        }
    )
    return plan


def label_in_focus(lab: dict[str, Any], fb: tuple[float, float, float, float]) -> bool:
    g = lab.get("geometry")
    if g is None or getattr(g, "is_empty", True):
        return False
    try:
        pt = g if isinstance(g, Point) else g.representative_point()
    except Exception:
        return False
    return fb[0] <= pt.x <= fb[2] and fb[1] <= pt.y <= fb[3]


def main_map_labels(labels: Sequence[dict[str, Any]], plan: InsetPlan) -> list[dict[str, Any]]:
    """Sin nombres de calle ni números de manzana en la zona ampliada del mapa principal."""
    return [
        lab
        for lab in labels
        if not (str(lab.get("layer_id") or "") in _MAIN_SUPPRESSED and label_in_focus(lab, plan.bounds))
    ]


def draw_focus_reference(c, plan: InsetPlan, bounds, frame: Box) -> None:
    x0, y0 = world_to_page(plan.bounds[0], plan.bounds[1], bounds, frame)
    x1, y1 = world_to_page(plan.bounds[2], plan.bounds[3], bounds, frame)
    c.saveState()
    c.setStrokeColor(HexColor("#1a1a1a"))
    c.setLineWidth(0.6)
    c.setDash([], 0)
    c.rect(x0, y0, x1 - x0, y1 - y0, stroke=1, fill=0)
    c.restoreState()


def draw_inset_background(c, plan: InsetPlan) -> None:
    b = plan.box
    c.saveState()
    c.setFillColor(white)
    c.rect(b.x, b.y, b.width, b.height, stroke=0, fill=1)
    c.restoreState()


def draw_inset_chrome(c, plan: InsetPlan) -> None:
    b = plan.box
    band_y = plan.map_box.y2
    c.saveState()
    c.setFillColor(white)
    c.rect(b.x, band_y, b.width, CAPTION_BAND, stroke=0, fill=1)
    c.setStrokeColor(HexColor("#1a1a1a"))
    c.setDash([], 0)
    c.setLineWidth(0.6)
    c.line(b.x, band_y, b.x2, band_y)
    c.setLineWidth(1.0)
    c.rect(b.x, b.y, b.width, b.height, stroke=1, fill=0)
    c.setFillColor(HexColor("#1a1a1a"))
    fs = 5.6
    caption = f"AMPLIACIÓN DE LA LOCALIDAD   ESCALA 1:{int(round(plan.scale)):,}".replace(",", " ")
    while c.stringWidth(caption, "Helvetica-Bold", fs) > b.width - 6 and fs > 3.6:
        fs -= 0.2
    c.setFont("Helvetica-Bold", fs)
    c.drawCentredString(b.x + b.width / 2.0, band_y + (CAPTION_BAND - fs) / 2.0 + fs * 0.12, caption)
    c.restoreState()
