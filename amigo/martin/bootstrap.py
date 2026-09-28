"""CLI: python -m amigo.martin.bootstrap [bootstrap|reconcile|validate|publish|smoke]"""

from __future__ import annotations

import argparse
import json
import sys
import traceback

from amigo.martin.publisher import regenerate_martin_config
from amigo.martin.settings import build_martin_database_url, catalog_mode
from amigo.martin.tile_publication import (
    export_attribute_contracts_manifest,
    publish_resource,
    reconcile_all,
    validate_resource,
)
from amigo.martin.diagnostics import diagnose_all, format_diagnose_report
from amigo.martin.mvt_smoke import smoke_table_mvt


def run_bootstrap(*, apply_grants: bool = True, output_path: str | None = None) -> dict:
    meta = regenerate_martin_config(apply_grants=apply_grants, output_path=output_path)
    meta["catalog_mode"] = catalog_mode()
    try:
        meta["martin_impl_url_hint"] = build_martin_database_url("impl").split("@")[-1]
        meta["martin_core_url_hint"] = build_martin_database_url("core").split("@")[-1]
    except Exception as exc:
        meta["url_build_error"] = str(exc)
    return meta


def _print_json(data: dict) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GroSIG Martin — bootstrap y contrato de atributos (Fase A + A10)",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="bootstrap",
        choices=["bootstrap", "reconcile", "validate", "publish", "smoke", "export-contracts", "diagnose-all"],
        help="bootstrap=YAML completo; reconcile=contrato+YAML; validate/publish/smoke=una tabla; diagnose-all=pipeline 21×",
    )
    parser.add_argument(
        "--output",
        "-o",
        help="Ruta de salida martin.yaml (solo bootstrap/reconcile)",
    )
    parser.add_argument(
        "--skip-grants",
        action="store_true",
        help="No aplicar GRANTs",
    )
    parser.add_argument("--json", action="store_true", help="Salida JSON")
    parser.add_argument("--table", "-t", help="Tabla GRO (validate, publish, smoke)")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Tras publish/reconcile, smoke MVT (muestra limitada en reconcile)",
    )
    parser.add_argument(
        "--no-validate-pg",
        action="store_true",
        help="Omitir validación PostgreSQL (reconcile/publish)",
    )
    args = parser.parse_args(argv)

    apply = not args.skip_grants
    cmd = args.command

    try:
        if cmd == "bootstrap":
            meta = run_bootstrap(apply_grants=apply, output_path=args.output)
            if args.json:
                _print_json(meta)
            else:
                print(f"OK mode={meta.get('catalog_mode')} yaml={meta.get('yaml')}")
                print(f"  GRO={meta.get('gro_count')} CORE={meta.get('core_count')}")
                if meta.get("needs_martin_restart"):
                    print("  → docker compose restart martin_thematic")
            return 0

        if cmd == "reconcile":
            meta = reconcile_all(
                validate_pg=not args.no_validate_pg,
                smoke=args.smoke,
                apply_grants=apply,
            )
            if args.json:
                _print_json(meta)
            else:
                ok = meta.get("ok", True)
                print(f"{'OK' if ok else 'WARN'} reconcile gro={meta.get('gro_count')}")
                if meta.get("contracts_manifest"):
                    print(f"  contratos: {meta['contracts_manifest']}")
                if meta.get("validation") and not meta["validation"].get("ok"):
                    print(f"  invalid={meta['validation'].get('invalid_count')} (ver --json)")
                pv = meta.get("publication_views") or {}
                if pv.get("gro_created") is not None:
                    print(
                        f"  views tiles: GRO={pv.get('gro_created')} "
                        f"CORE={pv.get('core_created')}"
                    )
                b = meta.get("bootstrap") or {}
                if b.get("needs_martin_reload"):
                    print("  → martin_thematic recargará en ~10s (reload_interval)")
                if b.get("needs_martin_thematic_restart") or b.get("needs_martin_restart"):
                    print("  → docker compose restart martin_thematic")
            return 0 if meta.get("ok", True) else 2

        if cmd == "export-contracts":
            path = export_attribute_contracts_manifest()
            if args.json:
                _print_json({"ok": True, "path": str(path)})
            else:
                print(f"OK contratos → {path}")
            return 0

        if cmd == "diagnose-all":
            report = diagnose_all(smoke=args.smoke)
            if args.json:
                _print_json(report)
            else:
                print(format_diagnose_report(report))
            return 0 if report.get("status") == "HEALTHY" else 2

        table = (args.table or "").strip().lower()
        if not table:
            print("Falta --table", file=sys.stderr)
            return 1

        if cmd == "validate":
            result = validate_resource(table)
            if args.json:
                _print_json(result)
            else:
                print(f"{result.get('status')}: {table} — {result.get('message')}")
            return 0 if result.get("status") in ("VALID", "VALID_WITH_WARNINGS") else 2

        if cmd == "publish":
            result = publish_resource(
                table,
                validate_pg=not args.no_validate_pg,
                smoke=args.smoke,
                apply_grants=apply,
            )
            if args.json:
                _print_json(result)
            else:
                print(f"{result.get('status')}: {table} — {result.get('message')}")
            return 0 if result.get("status") == "PUBLISHED" else 2

        if cmd == "smoke":
            result = smoke_table_mvt(table)
            if args.json:
                _print_json(result)
            else:
                print(f"{result.get('status')}: {table} — {result.get('message')}")
            return 0 if result.get("ok") else 2

    except Exception as exc:
        print(f"{cmd} failed: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
