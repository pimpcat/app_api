"""Sondeo de enlaces CPV por entidad (solo lectura).

Para cada entidad, año y archivo que consumen los watchers, prueba los
candidatos (variantes de mayúsculas, ``_m_``, ``_D_``, EUM) y reporta el primero
que exista. No descarga archivos: HEAD o GET Range de pocos bytes.

Usado por ``VERIFICAR_LINKS_CPV.bat`` / ``scripts/verify_cpv_links.py``.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Tuple
from urllib.request import Request, urlopen

from inegi_watcher.cpv_abbr import CVE_ENT_ABBR, CVE_ENT_ABBR_2000, cpv_url_variants

CDN = "https://www.inegi.org.mx/contenidos/programas/ccpv"
UA = "GroSIG-INEGI-Watcher/1.0 (+verificacion de enlaces; contacto institucional)"

FILE_SPECS: Tuple[Tuple[str, str, str, Callable[[str, str], str]], ...] = (
    ("2000", "poblacion", "xlsx", lambda c, a: f"{CDN}/2000/tabulados/CPyV2000_{a}_Poblacion.xlsx"),
    ("2000", "vivienda", "xlsx", lambda c, a: f"{CDN}/2000/tabulados/CPyV2000_{a}_Vivienda.xlsx"),
    ("2000", "iter", "zip", lambda c, a: f"{CDN}/2000/datosabiertos/cgpv2000_iter_{c}_csv.zip"),
    ("2010", "01_02B_MUNICIPAL", "xls", lambda c, a: f"{CDN}/2010/tabulados/Basico/01_02B_MUNICIPAL_{c}.xls"),
    ("2010", "14_04B_MUNICIPAL", "xls", lambda c, a: f"{CDN}/2010/tabulados/Basico/14_04B_MUNICIPAL_{c}.xls"),
    ("2020", "01_poblacion", "xlsx", lambda c, a: f"{CDN}/2020/tabulados/cpv2020_b_{a}_01_poblacion.xlsx"),
    ("2020", "16_vivienda", "xlsx", lambda c, a: f"{CDN}/2020/tabulados/cpv2020_b_{a}_16_vivienda.xlsx"),
    ("2020", "07_educacion", "xlsx", lambda c, a: f"{CDN}/2020/tabulados/cpv2020_b_{a}_07_educacion.xlsx"),
    (
        "2020",
        "08_caracteristicas_economicas",
        "xlsx",
        lambda c, a: f"{CDN}/2020/tabulados/cpv2020_b_{a}_08_caracteristicas_economicas.xlsx",
    ),
)

# Firma esperada por tipo (INEGI responde HTML con 200 en enlaces muertos: soft-404).
_MAGIC = {
    "xlsx": (b"PK\x03\x04",),
    "zip": (b"PK\x03\x04",),
    "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"\xd0\xcf\x11\xe0"),
}


def _magic_ok(kind: str, head: bytes) -> bool:
    """¿La cabecera descargada es del tipo esperado? (HTML siempre es False)."""
    return any(head.startswith(m) for m in _MAGIC.get(kind, ()))


def abbr_variants(cve_ent: str) -> List[str]:
    """Abreviaturas a probar (lower, TitleCase histórico, UPPER)."""
    cve = str(cve_ent).zfill(2)[-2:]
    out: List[str] = []
    for a in (
        CVE_ENT_ABBR.get(cve, ""),
        CVE_ENT_ABBR_2000.get(cve, ""),
        CVE_ENT_ABBR.get(cve, "").upper(),
    ):
        if a and a not in out:
            out.append(a)
    return out


def url_candidates(cve_ent: str, build: Callable[[str, str], str]) -> List[str]:
    """URLs candidatas para un archivo: casing × infijos × EUM (sin duplicados)."""
    cve = str(cve_ent).zfill(2)[-2:]
    base: List[str] = []
    for a in abbr_variants(cve):
        u = build(cve, a)
        if u not in base:
            base.append(u)
    return cpv_url_variants(base)


def _http_exists(url: str, kind: str = "xlsx", *, timeout: int = 25) -> bool:
    """Existe y es del tipo esperado: descarga solo la cabecera (Range 0-15)."""
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Referer": "https://www.inegi.org.mx/",
        "Range": "bytes=0-15",
    }
    try:
        with urlopen(Request(url, headers=headers), timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            head = resp.read(16)
    except Exception:  # noqa: BLE001
        return False
    return status in (200, 206) and _magic_ok(kind, head)


def verify(
    ents: List[str],
    *,
    exists: Callable[[str, str], bool] = _http_exists,
    delay: float = 0.3,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Sondea cada archivo por entidad; devuelve filas y resumen de faltantes."""
    rows: List[Dict[str, Any]] = []
    missing: Dict[Tuple[str, str], List[str]] = {}
    for ent in ents:
        cve = str(ent).zfill(2)[-2:]
        for year, name, kind, build in FILE_SPECS:
            found = None
            tried = 0
            for u in url_candidates(cve, build):
                tried += 1
                if exists(u, kind):
                    found = u
                    break
                if delay:
                    sleep(delay)
            rows.append(
                {"ent": cve, "year": year, "file": name, "url": found, "tried": tried}
            )
            if not found:
                missing.setdefault((year, name), []).append(cve)
    return {"rows": rows, "missing": {f"{y}/{n}": v for (y, n), v in missing.items()}}
