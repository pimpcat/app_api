"""Abreviaturas estatales para datos abiertos de Censos Económicos (CE).

CDN 2024: conjunto_de_datos_ce_{abbr}_{year}_csv.zip
Nota: Chiapas = ``chis`` (no ``chs`` del CPV ≥2020).
"""

from __future__ import annotations

from typing import Any, Dict, List

from inegi_watcher.cpv_abbr import cve_ent_from_profile

# Minúsculas usadas en ZIP CE 2024 (y 2019).
CVE_ENT_ABBR_CE: Dict[str, str] = {
    "01": "ags",
    "02": "bc",
    "03": "bcs",
    "04": "camp",
    "05": "coah",
    "06": "col",
    "07": "chis",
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


def abbr_ce(profile: Dict[str, Any] | None = None, *, cve_ent: str | None = None) -> str:
    cve = (cve_ent or cve_ent_from_profile(profile) or "12").zfill(2)
    return str(CVE_ENT_ABBR_CE.get(cve) or (profile or {}).get("slug") or "gro").strip().lower()


def abbr_ce_variants(profile: Dict[str, Any] | None = None) -> List[str]:
    low = abbr_ce(profile)
    out: List[str] = []
    for a in (low, low.upper()):
        if a and a not in out:
            out.append(a)
    return out
