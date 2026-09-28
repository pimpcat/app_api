"""Auditoría de salud del tema: catálogo (schema/defaults) vs CSS del portal.

El CSS vive en htdocs/atlas_gro/css (montado ro en /data/ui_css en el backend).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

THEME_IDS = ("claro", "oscuro")

_VAR_DECL_RE = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")
_VAR_REF_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)")
_HEX_RE = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$")
_RGB_RE = re.compile(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)$")
_TRIPLET_RE = re.compile(r"^\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*$")


def ui_css_dir() -> Optional[Path]:
    env = (os.getenv("THEME_CSS_DIR") or "").strip()
    here = Path(__file__).resolve().parent
    candidates = [Path(env)] if env else []
    candidates += [Path("/data/ui_css"), here.parent / "htdocs" / "atlas_gro" / "css"]
    for p in candidates:
        if (p / "layout.css").is_file():
            return p
    return None


def _block(css: str, selector_re: str) -> Dict[str, str]:
    m = re.search(selector_re + r"\s*\{(.*?)\n\}", css, re.S)
    if not m:
        return {}
    body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
    return {k: v.strip() for k, v in _VAR_DECL_RE.findall(body)}


def parse_layout_fallback(css: str) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """(:root, {tema: variables}) de los bloques base de layout.css."""
    root = _block(css, r"(?m)^:root")
    themes = {t: _block(css, r'(?m)^html\[data-theme="' + t + r'"\]') for t in THEME_IDS}
    return root, themes


def resolve_vars(value: str, scope: Dict[str, str], depth: int = 0) -> str:
    if depth > 8 or "var(" not in value:
        return value

    def _sub(m: re.Match) -> str:
        ref = scope.get(m.group(1))
        if ref is None:
            return (m.group(2) or m.group(0)).strip()
        return resolve_vars(ref, scope, depth + 1)

    return resolve_vars(_VAR_REF_RE.sub(_sub, value), scope, depth + 1)


def color_key(value: str) -> Optional[Tuple[float, ...]]:
    """Normaliza hex / rgb() / rgba() / triplete a (r, g, b, a)."""
    v = value.strip().lower()
    m = _HEX_RE.match(v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), round(a, 3))
    m = _RGB_RE.match(v)
    if m:
        a = float(m.group(4)) if m.group(4) is not None else 1.0
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)), round(a, 3))
    m = _TRIPLET_RE.match(v)
    if m:
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)), 1.0)
    return None


def _same(a: str, b: str) -> bool:
    ka, kb = color_key(a), color_key(b)
    if ka is not None and kb is not None:
        return ka == kb
    return re.sub(r"\s+", "", a.lower()) == re.sub(r"\s+", "", b.lower())


def schema_keys(schema: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for g in schema.get("token_groups") or []:
        for t in (g or {}).get("tokens") or []:
            if isinstance(t, dict) and t.get("key"):
                out.append(str(t["key"]))
    return out


_THIRD_PARTY = ("bootstrap", "maplibre", "mapbox")
_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_DECL_RE = re.compile(r"([\w-]+)\s*:\s*([^;]+)")
_LITERAL_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^()]*\)")
_THEME_SEL_RE = re.compile(r'html\[data-theme="(claro|oscuro)"\]')
_BG_PROPS = ("background", "background-color")
DERIVED_VARS = {"--accent", "--chart-js-bar-fill", "--chart-js-bar-stroke"}


def load_css_files(css_dir: Path) -> Dict[str, str]:
    """{ruta relativa: texto sin comentarios} de todos los .css (incluye terceros)."""
    out: Dict[str, str] = {}
    for p in sorted(css_dir.rglob("*.css")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # conserva saltos de línea para poder reportar números de línea
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
        out[p.relative_to(css_dir).as_posix()] = text
    return out


def _is_third_party(name: str) -> bool:
    low = name.lower()
    return low.endswith(".min.css") or any(t in low for t in _THIRD_PARTY)


def undefined_vars(files: Dict[str, str], token_keys: List[str]) -> List[Dict[str, Any]]:
    """var(--x) sin valor alterno que nadie define (ni CSS ni catálogo)."""
    defined = set(token_keys) | DERIVED_VARS
    for text in files.values():
        defined.update(k for k, _v in _VAR_DECL_RE.findall(text))
    found: Dict[str, Dict[str, Any]] = {}
    for name, text in files.items():
        if _is_third_party(name):
            continue
        for m in _VAR_REF_RE.finditer(text):
            var, fallback = m.group(1), m.group(2)
            if fallback is not None or var in defined:
                continue
            item = found.setdefault(var, {"var": var, "uses": 0, "first": ""})
            item["uses"] += 1
            if not item["first"]:
                item["first"] = f"{name}:{text.count(chr(10), 0, m.start()) + 1}"
    return sorted(found.values(), key=lambda x: -x["uses"])


def _luma(value: str) -> Optional[Tuple[float, float]]:
    c = color_key(value)
    if c is None:
        return None
    r, g, b, a = c
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255, a


def hardcoded_theme_colors(files: Dict[str, str]) -> Dict[str, Any]:
    """Colores literales en reglas por tema + fondos claros en oscuro / oscuros en claro."""
    per_file: Dict[str, Dict[str, int]] = {}
    suspicious: List[Dict[str, Any]] = []
    for name, text in files.items():
        if _is_third_party(name):
            continue
        for m in _RULE_RE.finditer(text):
            selector, body = m.group(1), m.group(2)
            themes = set(_THEME_SEL_RE.findall(selector))
            if len(themes) != 1:
                continue
            theme = themes.pop()
            for prop, value in _DECL_RE.findall(body):
                if prop.startswith("--"):
                    continue
                literals = _LITERAL_COLOR_RE.findall(value)
                if not literals:
                    continue
                counts = per_file.setdefault(name, {"claro": 0, "oscuro": 0})
                counts[theme] += len(literals)
                if prop not in _BG_PROPS or "option" in selector:
                    continue
                for lit in literals:
                    lum = _luma(lit)
                    if lum is None or lum[1] < 0.5:
                        continue
                    if (theme == "oscuro" and lum[0] > 0.8) or (theme == "claro" and lum[0] < 0.12):
                        line = text.count("\n", 0, m.start() + len(m.group(1)) - len(m.group(1).lstrip())) + 1
                        suspicious.append(
                            {
                                "file": name,
                                "line": line,
                                "theme": theme,
                                "selector": " ".join(selector.split())[:160],
                                "value": lit,
                            }
                        )
    total = {
        "claro": sum(v["claro"] for v in per_file.values()),
        "oscuro": sum(v["oscuro"] for v in per_file.values()),
    }
    return {"per_file": per_file, "total": total, "suspicious": suspicious}


def theme_health(schema: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    css_dir = ui_css_dir()
    if css_dir is None:
        return {"ok": True, "css_available": False}
    files = load_css_files(css_dir)
    layout = (css_dir / "layout.css").read_text(encoding="utf-8")
    hard = hardcoded_theme_colors(files)
    return {
        "ok": True,
        "css_available": True,
        "fallback_drift": fallback_drift(schema, defaults, layout),
        "undefined_vars": undefined_vars(files, schema_keys(schema)),
        "hardcoded": {"total": hard["total"], "per_file": hard["per_file"]},
        "suspicious": hard["suspicious"][:200],
        "suspicious_count": len(hard["suspicious"]),
    }


def fallback_drift(schema: Dict[str, Any], defaults: Dict[str, Any], layout_css: str) -> List[Dict[str, Any]]:
    """Diferencias entre layout.css (fallback) y catalog.defaults.json, por tema."""
    keys = schema_keys(schema)
    root, blocks = parse_layout_fallback(layout_css)
    issues: List[Dict[str, Any]] = []
    for tid in THEME_IDS:
        block = blocks.get(tid) or {}
        dtok = ((defaults.get("themes") or {}).get(tid) or {}).get("tokens") or {}
        scope = {**root, **block}
        for key in keys:
            css_raw = block.get(key)
            dval = dtok.get(key)
            if css_raw is None:
                issues.append({"theme": tid, "key": key, "kind": "missing_css"})
                continue
            if dval is None:
                issues.append({"theme": tid, "key": key, "kind": "missing_defaults"})
                continue
            css_val = resolve_vars(css_raw, scope)
            if not _same(css_val, str(dval)):
                issues.append(
                    {"theme": tid, "key": key, "kind": "diff", "css": css_val, "defaults": str(dval)}
                )
    return issues
