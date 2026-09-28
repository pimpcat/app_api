"""
Verificación Cartography Engine (P0 schema + P1 registry runtime + smoke oficiales).

Uso (host sin Python → Docker):

  docker exec fastapi_backend python -m cartography_engine.scripts.verify_cartography --schema-only

  docker exec -e CARTOGRAPHY_ENGINE_ENABLED=true -e CARTOGRAPHY_INTEGRATION=true ^
    fastapi_backend python -m cartography_engine.scripts.verify_cartography --official --out-dir /tmp/carto_smoke
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _run_schema_only(*, strict: bool, as_json: bool) -> int:
    from cartography_engine.product_registry import registry_public_payload
    from cartography_engine.template_schema_v1 import SCHEMA_VERSION, validate_all_templates_on_disk
    from cartography_engine.templates_loader import list_template_ids, load_template

    reports = validate_all_templates_on_disk(strict_official=strict)
    # P1: load_template(validate=True) debe aceptar todas las plantillas en disco
    load_errors: list[str] = []
    for tid in list_template_ids():
        try:
            load_template(tid, validate=True)
        except Exception as exc:
            load_errors.append(f"{tid}: {exc}")

    payload = {
        "schema_version": SCHEMA_VERSION,
        "registry": registry_public_payload(),
        "templates": [r.to_dict() for r in reports],
        "ok": all(r.ok for r in reports) and not load_errors,
        "error_count": sum(1 for r in reports if not r.ok) + len(load_errors),
        "warning_count": sum(
            1 for r in reports for i in r.issues if i.level == "warning"
        ),
        "load_errors": load_errors,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"schema_version={SCHEMA_VERSION}")
        print(f"registry_phase={payload['registry'].get('registry_phase')}")
        print(f"templates={len(reports)} ok={payload['ok']} errors={payload['error_count']} warnings={payload['warning_count']}")
        for r in reports:
            mark = "OK" if r.ok else "FAIL"
            print(f"  [{mark}] {r.template_id} product={r.product_key} layers={r.layer_count}")
            for issue in r.issues:
                if issue.level == "error" or (issue.level == "warning" and not r.ok):
                    print(f"       {issue.level}: {issue.path}: {issue.message}")
        for err in load_errors:
            print(f"  [LOAD_FAIL] {err}")
        if payload["ok"]:
            print("SCHEMA_OK")
        else:
            print("SCHEMA_FAIL")
    return 0 if payload["ok"] else 1


def _run_official_smoke(out_dir: Path) -> int:
    from cartography_engine.models import GenerateMapRequest
    from cartography_engine.product_registry import SMOKE_FIXTURES
    from cartography_engine.services import generate_map

    out_dir.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    for fix in SMOKE_FIXTURES:
        label = fix.get("label") or fix["template_id"]
        try:
            pdf, name, media = generate_map(
                GenerateMapRequest(
                    template_id=fix["template_id"],
                    format="pdf",
                    params=dict(fix.get("params") or {}),
                )
            )
            if media != "application/pdf" or not pdf.startswith(b"%PDF"):
                raise RuntimeError(f"salida no PDF ({media})")
            if len(pdf) < 2000:
                raise RuntimeError(f"PDF demasiado pequeño ({len(pdf)} bytes)")
            path = out_dir / name
            path.write_bytes(pdf)
            print(f"OK  {label}: {path.name} ({len(pdf)} bytes)")
        except Exception as exc:
            failures.append(f"{label}: {exc}")
            print(f"FAIL {label}: {exc}", file=sys.stderr)
    if failures:
        print(f"OFFICIAL_SMOKE_FAIL ({len(failures)})")
        return 1
    print("OFFICIAL_SMOKE_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica GroSIG Cartography Engine")
    parser.add_argument(
        "--schema-only",
        action="store_true",
        help="P0: valida Template Schema v1 de todas las plantillas (sin PostGIS)",
    )
    parser.add_argument(
        "--official",
        action="store_true",
        help="P0: smoke PDF de productos oficiales (requiere PostGIS cartography)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Salida JSON (con --schema-only)",
    )
    parser.add_argument(
        "--no-strict-official",
        action="store_true",
        help="Con --schema-only: no exigir product registry",
    )
    parser.add_argument("--cve-mun", default="", help="Si se indica, genera croquis municipal")
    parser.add_argument(
        "--atlas-list",
        default="",
        help="Lista CVE separada por comas para atlas multipágina (p. ej. 001,029,035)",
    )
    parser.add_argument(
        "--geopdf",
        action="store_true",
        help="Además genera croquis/atlas en format=geopdf",
    )
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parents[1] / "tests"),
        help="Directorio de salida para PDFs",
    )
    args = parser.parse_args(argv)

    if args.schema_only:
        return _run_schema_only(strict=not args.no_strict_official, as_json=args.json)

    if args.official:
        return _run_official_smoke(Path(args.out_dir))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from cartography_engine import __version__
    from cartography_engine.layouts import build_layout
    from cartography_engine.models import GenerateMapRequest
    from cartography_engine.services import generate_map, health_payload

    layout = build_layout()
    assert layout.map_frame.width > 0
    print("layout: OK")

    health = health_payload()
    print(
        "health:",
        {
            k: health.get(k)
            for k in ("engine", "version", "status", "schema_version", "registry_phase")
        },
    )
    assert "multi_page_atlas" in health.get("capabilities", [])
    assert "atlas_municipal" in health.get("templates", [])
    assert "plu_multipage" in health.get("capabilities", [])
    assert "geopdf" in health.get("capabilities", [])
    assert "geopdf" in health.get("formats", [])
    assert "product_registry_runtime" in health.get("capabilities", [])
    assert "template_schema_v1" in health.get("capabilities", [])
    assert str(health.get("version") or __version__).startswith("1.")
    assert health.get("schema_version") == "1.0"
    assert health.get("registry_phase") == "P9"
    assert "product_draft_store" in health.get("capabilities", [])
    assert "cartography_studio_mvp" in health.get("capabilities", [])
    assert "engine_contracts_p4" in health.get("capabilities", [])
    assert "render_metrics" in health.get("capabilities", [])
    assert "data_source_registry" in health.get("capabilities", [])
    assert "instance_overrides" in health.get("capabilities", [])
    assert "managed_datasources" in health.get("capabilities", [])
    assert "custom_product_builder" in health.get("capabilities", [])
    assert health.get("contracts_version") == "1.0"
    assert health.get("datasource_registry_version") in ("1.0", "1.1")
    assert any(
        p.get("product_key") == "plano_localidad" for p in (health.get("official_products") or [])
    )

    pdf, name, _ = generate_map(GenerateMapRequest(template_id="demo_blank"))
    demo_path = out_dir / name
    demo_path.write_bytes(pdf)
    assert pdf.startswith(b"%PDF")
    print(f"demo: OK ({demo_path}, {len(pdf)} bytes)")

    svg, svg_name, _ = generate_map(GenerateMapRequest(template_id="demo_blank", format="svg"))
    svg_path = out_dir / svg_name
    svg_path.write_bytes(svg)
    assert b"<svg" in svg
    print(f"demo svg: OK ({svg_path}, {len(svg)} bytes)")

    if args.cve_mun:
        pdf2, name2, _ = generate_map(
            GenerateMapRequest(
                template_id="croquis_municipal",
                params={"cve_mun": args.cve_mun},
            )
        )
        croquis_path = out_dir / name2
        croquis_path.write_bytes(pdf2)
        assert pdf2.startswith(b"%PDF")
        print(f"croquis: OK ({croquis_path}, {len(pdf2)} bytes)")

        svg2, name_svg2, _ = generate_map(
            GenerateMapRequest(
                template_id="croquis_municipal",
                params={"cve_mun": args.cve_mun},
                format="svg",
            )
        )
        croquis_svg = out_dir / name_svg2
        croquis_svg.write_bytes(svg2)
        assert b"<svg" in svg2
        print(f"croquis svg: OK ({croquis_svg}, {len(svg2)} bytes)")

        if args.geopdf:
            geo, geo_name, _ = generate_map(
                GenerateMapRequest(
                    template_id="croquis_municipal",
                    params={"cve_mun": args.cve_mun},
                    format="geopdf",
                )
            )
            geo_path = out_dir / geo_name
            geo_path.write_bytes(geo)
            assert geo.startswith(b"%PDF")
            assert "_geo" in geo_name
            print(f"geopdf: OK ({geo_path}, {len(geo)} bytes)")
    else:
        print("croquis: skipped (pasa --cve-mun)")

    if args.atlas_list:
        cves = [p.strip() for p in args.atlas_list.replace(";", ",").split(",") if p.strip()]
        atlas_pdf, atlas_name, _ = generate_map(
            GenerateMapRequest(
                template_id="atlas_municipal",
                format="pdf",
                params={"cve_mun_list": cves, "cover": True},
            )
        )
        atlas_path = out_dir / atlas_name
        atlas_path.write_bytes(atlas_pdf)
        assert atlas_pdf.startswith(b"%PDF")
        print(f"atlas: OK ({atlas_path}, {len(atlas_pdf)} bytes, {len(cves)} municipios)")
        if args.geopdf:
            atlas_geo, atlas_geo_name, _ = generate_map(
                GenerateMapRequest(
                    template_id="atlas_municipal",
                    format="geopdf",
                    params={"cve_mun_list": cves, "cover": True},
                )
            )
            p = out_dir / atlas_geo_name
            p.write_bytes(atlas_geo)
            assert atlas_geo.startswith(b"%PDF")
            print(f"atlas geopdf: OK ({p}, {len(atlas_geo)} bytes)")
    else:
        print("atlas: skipped (pasa --atlas-list)")

    print("VERIFY_OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"VERIFY_FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
