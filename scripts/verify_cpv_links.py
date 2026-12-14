"""Verifica qué tabulados CPV publica INEGI para las 32 entidades (solo lectura).

Uso (dentro del contenedor API, vía VERIFICAR_LINKS_CPV.bat):
    python /app/scripts/verify_cpv_links.py [--ent 15] [--delay 0.3]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inegi_watcher.cpv_links import verify  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sondeo de enlaces CPV por entidad")
    ap.add_argument("--ent", default="", help="Solo una entidad (01..32)")
    ap.add_argument("--delay", type=float, default=0.3, help="Pausa entre sondeos (s)")
    args = ap.parse_args(argv)
    ents = [args.ent.zfill(2)] if args.ent else [f"{n:02d}" for n in range(1, 33)]
    out = verify(ents, delay=args.delay)
    print(f"{'ent':3} {'año':5} {'archivo':32} {'estado':6} {'int':4} url")
    for r in out["rows"]:
        print(
            f"{r['ent']:3} {r['year']:5} {r['file']:32} "
            f"{'OK' if r['url'] else 'FALTA':6} {r['tried']:<4} {r['url'] or '-'}"
        )
    print()
    print("Resumen sin archivo estatal (usarán EUM/ITER o fallarán):")
    if not out["missing"]:
        print("  (ninguno)")
    for k, v in out["missing"].items():
        print(f"  {k}: {', '.join(v)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
