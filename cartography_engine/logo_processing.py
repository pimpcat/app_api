"""Tratamiento de logos para PDF: un solo punto para tira, croquis/condensado y diagnóstico.

Variantes (reproducen el comportamiento histórico en modo ``umbral``):

* ``strip``   — tira de localidad: negro casi puro → transparente + recorte.
* ``croquis`` — croquis / condensado: negro, blanco casi puros y alfa bajo → transparente + recorte.

``bordes`` solo quita esos colores cuando están conectados al borde de la imagen
(no abre huecos en letras negras ni en zonas blancas internas).
El archivo original nunca se modifica; la caché se invalida por mtime/tamaño.
"""

from __future__ import annotations

from collections import deque
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from cartography_engine.branding import get_branding, resolve_logo_paths

BG_MODES = ("umbral", "bordes")
DEFAULT_BG_MODE = "umbral"
VARIANTS = ("strip", "croquis")

# Alto máximo del logo en el croquis (pt); ver pdf/croquis_panel._draw_logos.
CROQUIS_MAX_H_PT = 380.0

Pixel = Tuple[int, int, int, int]


def _strip_bg(px: Pixel) -> bool:
    r, g, b, _a = px
    return r < 28 and g < 28 and b < 28


def _croquis_bg(px: Pixel) -> bool:
    r, g, b, a = px
    return a < 10 or (r < 30 and g < 30 and b < 30) or (r > 248 and g > 248 and b > 248)


_PREDICATES: Dict[str, Callable[[Pixel], bool]] = {"strip": _strip_bg, "croquis": _croquis_bg}


def current_bg_mode() -> str:
    mode = str(get_branding().get("logo_bg_mode") or DEFAULT_BG_MODE)
    return mode if mode in BG_MODES else DEFAULT_BG_MODE


def _edge_mask(pixels: List[Pixel], w: int, h: int, pred: Callable[[Pixel], bool]) -> bytearray:
    """1 = pixel de fondo conectado (4-vecinos) al borde."""
    mask = bytearray(w * h)
    queue: deque[int] = deque()

    def seed(i: int) -> None:
        if not mask[i] and pred(pixels[i]):
            mask[i] = 1
            queue.append(i)

    for x in range(w):
        seed(x)
        seed((h - 1) * w + x)
    for y in range(h):
        seed(y * w)
        seed(y * w + w - 1)
    while queue:
        i = queue.popleft()
        x, y = i % w, i // w
        if x > 0:
            seed(i - 1)
        if x < w - 1:
            seed(i + 1)
        if y > 0:
            seed(i - w)
        if y < h - 1:
            seed(i + w)
    return mask


def _clean(im, variant: str, bg_mode: str):
    pred = _PREDICATES[variant]
    pixels = list(im.getdata())
    clear: Pixel = (0, 0, 0, 0)
    if bg_mode == "bordes":
        mask = _edge_mask(pixels, im.width, im.height, pred)
        cleaned = [clear if mask[i] else px for i, px in enumerate(pixels)]
    else:
        cleaned = [clear if pred(px) else px for px in pixels]
    im.putdata(cleaned)
    return im


def _process_image(path: Path, variant: str, bg_mode: str):
    from PIL import Image

    im = _clean(Image.open(path).convert("RGBA"), variant, bg_mode)
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    return im


@lru_cache(maxsize=32)
def _processed_cached(path_str: str, mtime_ns: int, size: int, variant: str, bg_mode: str) -> bytes:
    im = _process_image(Path(path_str), variant, bg_mode)
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def processed_logo_png(path: Path, variant: str, bg_mode: Optional[str] = None) -> bytes:
    """PNG tratado (fondo transparente + recorte) tal como se dibuja en el PDF."""
    if variant not in VARIANTS:
        raise ValueError(f"Variante inválida: {variant}")
    mode = bg_mode if bg_mode in BG_MODES else current_bg_mode()
    resolved = Path(path).resolve()
    st = resolved.stat()
    return _processed_cached(str(resolved), st.st_mtime_ns, st.st_size, variant, mode)


def primary_logo_path() -> Optional[Path]:
    """Logo único de tira / croquis / condensado.

    Orden: ``primary_logo`` de branding (si está en uso y existe) → nombre con
    «cesieg» → primero en uso.
    """
    paths = resolve_logo_paths()
    configured = str(get_branding().get("primary_logo") or "").strip()
    if configured:
        stem = Path(configured).stem.lower()
        for path in paths:
            if path.name == configured or path.stem.lower() == stem:
                return path
    for path in paths:
        if "cesieg" in path.stem.lower():
            return path
    return paths[0] if paths else None


def _level_rank(level: str) -> int:
    return {"ok": 0, "warn": 1, "bad": 2}.get(level, 0)


@lru_cache(maxsize=64)
def _analyze_cached(path_str: str, mtime_ns: int, size: int, bg_mode: str) -> Dict[str, Any]:
    from PIL import Image

    path = Path(path_str)
    checks: List[Dict[str, str]] = []

    def add(level: str, msg: str) -> None:
        checks.append({"level": level, "msg": msg})

    with Image.open(path) as src:
        fmt = (src.format or path.suffix.lstrip(".")).upper()
        has_alpha = src.mode in ("RGBA", "LA") or (src.mode == "P" and "transparency" in src.info)
        full_w, full_h = src.size
        im = src.convert("RGBA")
    if max(im.size) > 800:
        im.thumbnail((800, 800))
    w, h = im.size
    pixels = list(im.getdata())
    total = max(1, w * h)

    border_idx = (
        list(range(w))
        + [(h - 1) * w + x for x in range(w)]
        + [y * w for y in range(h)]
        + [y * w + w - 1 for y in range(h)]
    )
    counts = {"transparente": 0, "negro": 0, "blanco": 0, "color": 0}
    for i in border_idx:
        r, g, b, a = pixels[i]
        if a < 10:
            counts["transparente"] += 1
        elif r < 30 and g < 30 and b < 30:
            counts["negro"] += 1
        elif r > 248 and g > 248 and b > 248:
            counts["blanco"] += 1
        else:
            counts["color"] += 1
    bg = max(counts, key=lambda k: counts[k])

    interior: Dict[str, float] = {}
    crop_pct: Dict[str, float] = {}
    cropped_h: Dict[str, int] = {}
    for variant, pred in _PREDICATES.items():
        edge = _edge_mask(pixels, w, h, pred)
        flagged = [pred(px) and pixels[i][3] >= 10 for i, px in enumerate(pixels)]
        inner = sum(1 for i, f in enumerate(flagged) if f and not edge[i])
        content = sum(1 for i, px in enumerate(pixels) if px[3] >= 10 and not edge[i])
        interior[variant] = round(100.0 * inner / max(1, content), 1)
        tmp = im.copy()
        _clean(tmp, variant, bg_mode)
        bbox = tmp.getbbox()
        if bbox:
            bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
            crop_pct[variant] = round(100.0 * (1 - (bw * bh) / total), 1)
            cropped_h[variant] = int(round(bh * full_h / h))
        else:
            crop_pct[variant] = 100.0
            cropped_h[variant] = 0

    if bg == "transparente":
        add("ok", "Fondo transparente")
    elif bg in ("negro", "blanco"):
        add("ok", f"Fondo {bg}: se quita automáticamente en tira/croquis")
    else:
        add("bad", "Fondo de color: no se quita automáticamente (use PNG con fondo transparente)")

    if not has_alpha:
        add("warn", f"{fmt} sin transparencia: en el encabezado de hojas se verá su fondo")

    if not cropped_h["croquis"]:
        add("bad", "Tras quitar el fondo no queda contenido visible")
    else:
        dpi = cropped_h["croquis"] / (CROQUIS_MAX_H_PT / 72.0)
        if dpi >= 150:
            add("ok", f"Resolución suficiente (~{int(dpi)} ppp al tamaño del croquis)")
        elif dpi >= 90:
            add("warn", f"Resolución justa (~{int(dpi)} ppp al tamaño del croquis)")
        else:
            add("bad", f"Resolución baja (~{int(dpi)} ppp): se verá pixelado en el croquis")

    if max(crop_pct.values()) >= 40:
        add("warn", f"Margen grande: se recorta ~{int(max(crop_pct.values()))} % del lienzo")

    for variant, label, colors in (("strip", "tira", "negro"), ("croquis", "croquis", "negro/blanco")):
        pct = interior[variant]
        if pct < 0.5:
            continue
        if bg_mode == "bordes":
            add("ok", f"{pct} % de {colors} interno se conserva en {label} (modo bordes)")
        else:
            add(
                "warn" if pct < 5 else "bad",
                f"{pct} % del logo es {colors} interno: en {label} quedará transparente "
                "(huecos). Pruebe «solo desde los bordes»",
            )

    level = max((c["level"] for c in checks), key=_level_rank, default="ok")
    return {
        "level": level,
        "checks": checks,
        "background": bg,
        "format": fmt,
        "has_alpha": has_alpha,
        "crop_pct": crop_pct,
        "interior_pct": interior,
        "bg_mode": bg_mode,
    }


def analyze_logo(path: Path, bg_mode: Optional[str] = None) -> Dict[str, Any]:
    """Semáforo de un logo: fondo, transparencia, resolución, margen y riesgo de huecos."""
    mode = bg_mode if bg_mode in BG_MODES else current_bg_mode()
    resolved = Path(path).resolve()
    st = resolved.stat()
    try:
        return dict(_analyze_cached(str(resolved), st.st_mtime_ns, st.st_size, mode))
    except Exception as exc:  # imagen corrupta / formato no legible
        return {
            "level": "bad",
            "checks": [{"level": "bad", "msg": f"No se pudo leer la imagen: {exc}"}],
            "bg_mode": mode,
        }
