"""Abreviaturas estatales INEGI para nombres de tabulados CPV (multi-instancia).

Usado por watchers de indicadores que descargan
`cpv{year}_b_{abbr}_01_poblacion.xlsx` (≥2020) u otros patrones con {abbr}/{Abbr}.
"""

from __future__ import annotations

from typing import Any, Dict, List

# Minúsculas: CPV ≥2020 (cpv2020_b_gro_01_poblacion.xlsx).
CVE_ENT_ABBR: Dict[str, str] = {
    "01": "ags",
    "02": "bc",
    "03": "bcs",
    "04": "cam",
    "05": "coa",
    "06": "col",
    "07": "chs",
    "08": "chih",
    "09": "cdmx",
    "10": "dgo",
    "11": "gto",
    "12": "gro",
    "13": "hgo",
    "14": "jal",
    "15": "mex",
    "16": "mich",
    "17": "mor",
    "18": "nay",
    "19": "nl",
    "20": "oax",
    "21": "pue",
    "22": "qro",
    "23": "qroo",
    "24": "slp",
    "25": "sin",
    "26": "son",
    "27": "tab",
    "28": "tamps",
    "29": "tlax",
    "30": "ver",
    "31": "yuc",
    "32": "zac",
}

# TitleCase CPV 2000: CPyV2000_{Abbr}_Poblacion.xlsx (excepciones Df/Chis/Coah).
CVE_ENT_ABBR_2000: Dict[str, str] = {
    "01": "Ags",
    "02": "Bc",
    "03": "Bcs",
    "04": "Camp",
    "05": "Coah",
    "06": "Col",
    "07": "Chis",
    "08": "Chih",
    "09": "Df",
    "10": "Dgo",
    "11": "Gto",
    "12": "Gro",
    "13": "Hgo",
    "14": "Jal",
    "15": "Mex",
    "16": "Mich",
    "17": "Mor",
    "18": "Nay",
    "19": "Nl",
    "20": "Oax",
    "21": "Pue",
    "22": "Qro",
    "23": "Qroo",
    "24": "Slp",
    "25": "Sin",
    "26": "Son",
    "27": "Tab",
    "28": "Tamps",
    "29": "Tlax",
    "30": "Ver",
    "31": "Yuc",
    "32": "Zac",
}


def cve_ent_from_profile(profile: Dict[str, Any] | None) -> str:
    from inegi_watcher.territory import default_watcher_cve_ent

    cve = str((profile or {}).get("cve_ent") or "").strip()
    return cve.zfill(2) if cve else default_watcher_cve_ent()


def abbr_lower(profile: Dict[str, Any] | None) -> str:
    cve = cve_ent_from_profile(profile)
    return str(
        CVE_ENT_ABBR.get(cve) or (profile or {}).get("slug") or ""
    ).strip().lower()


def abbr_2000(profile: Dict[str, Any] | None) -> str:
    cve = cve_ent_from_profile(profile)
    mapped = CVE_ENT_ABBR_2000.get(cve)
    if mapped:
        return str(mapped)
    base = abbr_lower(profile)
    return base[:1].upper() + base[1:] if base else ""


def abbr_url_variants(profile: Dict[str, Any] | None) -> List[str]:
    """Variantes de casing por si el CDN distingue mayúsculas."""
    low = abbr_lower(profile)
    title = abbr_2000(profile)
    out: List[str] = []
    for a in (low, title, low.upper(), title.lower()):
        if a and a not in out:
            out.append(a)
    return out
