"""Tests unitarios del watcher INEGI (parse + perfil)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def test_parse_catalog_html_extracts_upc_and_edition():
    from inegi_watcher.scrape import parse_catalog_html

    html = """
    <table>
      <tr>
        <td><a href="/app/biblioteca/ficha.html?upc=794551196649">
          Marco Geoestadístico, Encuesta Intercensal 2025</a></td>
        <td>Edición 2026</td>
      </tr>
      <tr>
        <td><a href="ficha.html?upc=794551066253">Marco Geoestadístico 2025</a></td>
        <td>Edición 2025</td>
      </tr>
    </table>
    """
    items = parse_catalog_html(html, {})
    upcs = [i["upc"] for i in items]
    assert "794551196649" in upcs
    assert "794551066253" in upcs
    by_upc = {i["upc"]: i for i in items}
    assert by_upc["794551196649"].get("edition") == "2026"
    assert by_upc["794551066253"].get("edition") == "2025"
    assert items[0]["upc"] == "794551196649"


def test_parse_api_mapas_filters_and_sorts():
    from inegi_watcher.scrape import parse_api_mapas

    data = {
        "success": True,
        "list": {
            "mapas": [
                {
                    "key": "794551163061",
                    "titulo": "Marco Geoestadístico 2025",
                    "edicion": 2025,
                    "url": "/app/biblioteca/ficha.html?upc=794551163061",
                },
                {
                    "key": "794551196649",
                    "titulo": "Marco Geoestadístico, Encuesta Intercensal 2025",
                    "edicion": 2026,
                    "url": "/app/biblioteca/ficha.html?upc=794551196649",
                },
                {
                    "key": "999",
                    "titulo": "Otro producto sin marco",
                    "edicion": 2026,
                },
            ]
        },
    }
    items = parse_api_mapas(data, {})
    assert [i["upc"] for i in items] == ["794551196649", "794551163061"]
    assert items[0]["edition"] == "2026"


def test_select_canonical_latest_skips_encuesta_and_year_mismatch():
    from inegi_watcher.scrape import annotate_latest_eligibility, select_canonical_latest

    items = [
        {
            "upc": "794551196649",
            "title": "Marco Geoestadístico, Encuesta Intercensal 2025",
            "edition": "2026",
        },
        {
            "upc": "794551067284",
            "title": "Marco Geoestadístico, Censo Agropecuario 2022",
            "edition": "2023",
        },
        {
            "upc": "889463807469",
            "title": "Marco Geoestadístico. Censo de Población y Vivienda 2020",
            "edition": "2020",
        },
        {
            "upc": "794551163061",
            "title": "Marco Geoestadístico 2025",
            "edition": "2025",
        },
        {
            "upc": "794551132173",
            "title": "Marco Geoestadístico 2024",
            "edition": "2024",
        },
    ]
    annotated = annotate_latest_eligibility(items, {})
    by_upc = {i["upc"]: i for i in annotated}
    assert by_upc["794551196649"]["latest_skip_reason"] == "operativo_censo_o_encuesta"
    assert by_upc["794551067284"]["latest_skip_reason"] == "operativo_censo_o_encuesta"
    assert by_upc["889463807469"]["latest_skip_reason"] == "operativo_censo_o_encuesta"
    assert by_upc["794551163061"]["latest_eligible"] is True
    latest = select_canonical_latest(items, {})
    assert latest is not None
    assert latest["upc"] == "794551163061"
    assert latest["edition"] == "2025"


def test_mark_sole_canonical_latest_aps_style():
    from inegi_watcher.scrape import (
        annotate_latest_eligibility,
        mark_sole_canonical_latest,
        select_canonical_latest,
    )

    items = [
        {
            "upc": "794551132197",
            "title": "Información sobre la gestión municipal de los servicios de agua y saneamiento 2023",
            "edition": "2025",
        },
        {
            "upc": "889463858560",
            "title": "Información geoespacial sobre la gestión municipal de los servicios de agua y saneamiento",
            "edition": "2023",
        },
    ]
    profile = {"latest_require_title_year_match": False, "latest_exclude_regex": ""}
    annotated = annotate_latest_eligibility(items, profile)
    assert all(it["latest_eligible"] for it in annotated)
    latest = select_canonical_latest(annotated, profile)
    assert latest["upc"] == "794551132197"
    sole = mark_sole_canonical_latest(annotated, latest)
    by_upc = {i["upc"]: i for i in sole}
    assert by_upc["794551132197"]["latest_eligible"] is True
    assert by_upc["889463858560"]["latest_eligible"] is False
    assert by_upc["889463858560"]["latest_skip_reason"] == "edición anterior"


def test_shp_map_resolves_visor_stems_agnostic():
    from inegi_watcher.shp_map import resolve_shp_stem, visor_layers

    assert resolve_shp_stem("12a", "12")["amigo_key"] == "c_a"
    assert resolve_shp_stem("12e", "12")["amigo_key"] == "c_e"
    # c_loc_punto / lpr: otra fuente, no este tubo
    lpr = resolve_shp_stem("17lpr", "17")
    assert lpr is not None
    assert lpr["amigo_key"] is None
    assert lpr["target"] == "deferred_other_source"
    assert lpr["include_in_bandeja"] is False
    # CORE fuera de este tubo
    ent = resolve_shp_stem("12ent", "12")
    assert ent is not None
    assert ent["amigo_key"] is None
    assert ent["target"] == "deferred_core"
    assert ent["include_in_bandeja"] is False
    assert resolve_shp_stem("12pe", "12")["include_in_bandeja"] is False
    keys = {r["amigo_key"] for r in visor_layers("12")}
    assert keys == {"c_a", "c_ar", "c_m", "c_e", "c_l"}
    assert resolve_shp_stem("12a", "") is None


def test_slugify_and_require_territory_from_profile():
    from inegi_watcher.territory import _slugify_entidad, require_territory

    assert _slugify_entidad("Guerrero") == "guerrero"
    assert _slugify_entidad("México") == "mexico"
    t = require_territory({"cve_ent": "12", "slug": "guerrero"})
    assert t["cve_ent"] == "12"
    assert t["slug"] == "guerrero"


def test_download_progress_roundtrip(tmp_path: Path, monkeypatch):
    from inegi_watcher import download as dl

    monkeypatch.setattr(dl, "staging_root", lambda *_a, **_k: tmp_path / "staging")
    written = dl.write_progress(
        {
            "status": "downloading",
            "bytes_done": 50_000_000,
            "bytes_total": 116_180_603,
            "upc": "794551163061",
        }
    )
    assert written["percent"] == 43.0
    assert "MB" in written["bytes_done_human"]
    loaded = dl.read_progress()
    assert loaded is not None
    assert loaded["status"] == "downloading"
    assert loaded["upc"] == "794551163061"


def test_format_bytes_and_finalize_probe_rejects_html_head():
    from inegi_watcher.download import _finalize_probe, format_bytes

    assert "MB" in format_bytes(116_180_603)
    assert "GB" in format_bytes(2_900_136_941)
    bad = _finalize_probe(
        "https://example/12_guerrero.zip",
        {
            "ok": True,
            "content_type": "text/html",
            "content_length": None,
            "probed_via": "head",
        },
    )
    assert bad["ok"] is False
    good = _finalize_probe(
        "https://example/12_guerrero.zip",
        {
            "ok": True,
            "content_type": "application/x-zip-compressed",
            "content_length": 116_180_603,
            "probed_via": "range",
        },
    )
    assert good["ok"] is True
    assert good["content_length_human"].endswith("MB")
    huge = _finalize_probe(
        "https://example/794551163061_s.zip",
        {
            "ok": True,
            "content_type": "application/x-zip-compressed",
            "content_length": 2_900_136_941,
            "probed_via": "range",
        },
    )
    assert "size_warning" in huge


def test_inventory_classifies_visor_from_fixture_zip(tmp_path: Path, monkeypatch):
    import zipfile

    from inegi_watcher import profile as prof
    from inegi_watcher.adapt import inventory_state_zip

    path = tmp_path / "inegi_watcher.json"
    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)
    data = prof.default_profile()
    data["cve_ent"] = "12"
    data["slug"] = "guerrero"
    prof.save_profile(data)

    zip_path = tmp_path / "12_guerrero.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for stem in ("12a", "12ar", "12m", "12e", "12l", "12lpr", "12ent", "12pe"):
            zf.writestr(f"{stem}.shp", b"fake")
            zf.writestr(f"{stem}.dbf", b"fake")

    out = inventory_state_zip(zip_path=str(zip_path))
    assert out["ok"] is True
    inv = out["inventory"]
    assert inv["visor_count"] == 5
    assert inv["missing_visor_amigo_keys"] == []
    keys = {x["amigo_key"] for x in inv["visor_layers"]}
    assert keys == {"c_a", "c_ar", "c_m", "c_e", "c_l"}
    assert any(x["target"] == "deferred_core" for x in inv["deferred_layers"])
    assert any(x["target"] == "deferred_other_source" for x in inv["deferred_layers"])


def test_staging_zip_diag_when_path_missing(tmp_path: Path, monkeypatch):
    from inegi_watcher import profile as prof
    from inegi_watcher.adapt import staging_zip_diag

    path = tmp_path / "inegi_watcher.json"
    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)
    data = prof.default_profile()
    data["cve_ent"] = "12"
    data["slug"] = "guerrero"
    data["last_download"] = {
        "upc": "794551163061",
        "path": str(tmp_path / "no_existe" / "12_guerrero.zip"),
        "status": "downloaded",
    }
    prof.save_profile(data)
    diag = staging_zip_diag()
    assert diag["last_download_path_exists"] is False
    assert "volumen" in (diag.get("hint") or "").lower() or "disco" in (diag.get("hint") or "").lower()


def test_package_and_delete_staging(tmp_path: Path, monkeypatch):
    import zipfile

    from inegi_watcher import adapt as ad
    from inegi_watcher import download as dl
    from inegi_watcher import profile as prof
    from inegi_watcher.adapt import package_visor_for_bandeja
    from inegi_watcher.download import delete_staging

    path = tmp_path / "inegi_watcher.json"
    staging = tmp_path / "staging"

    def _staging(*_a, **_k) -> Path:
        return staging

    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)
    # adapt importa staging_root por nombre: hay que parchear ambos módulos
    monkeypatch.setattr(dl, "staging_root", _staging)
    monkeypatch.setattr(ad, "staging_root", _staging)

    data = prof.default_profile()
    data["cve_ent"] = "12"
    data["slug"] = "guerrero"
    data["last_download"] = {
        "upc": "794551163061",
        "edition": "2025",
        "title": "Marco Geoestadístico 2025",
    }
    data["last_run"] = {
        "latest": {
            "upc": "794551163061",
            "edition": "2025",
            "title": "Marco Geoestadístico 2025",
        }
    }
    prof.save_profile(data)

    art = staging / "794551163061" / "12_guerrero"
    art.mkdir(parents=True)
    zip_path = art / "12_guerrero.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for stem in ("12a", "12ar", "12m", "12e", "12l"):
            zf.writestr(f"{stem}.shp", b"FAKE_SHP")
            zf.writestr(f"{stem}.dbf", b"FAKE_DBF")
            zf.writestr(f"{stem}.shx", b"FAKE_SHX")
            zf.writestr(f"{stem}.prj", b"FAKE_PRJ")
    data["last_download"]["path"] = str(zip_path)
    prof.save_profile(data)

    packed = package_visor_for_bandeja(upc="794551163061", force=True)
    assert packed["ok"] is True
    assert packed["status"] == "packaged"
    pkg = packed["package"]
    assert pkg["items_count"] == 5
    assert str(pkg["package_dir"]).startswith(str(staging))
    man = Path(pkg["manifest_path"])
    assert man.is_file()
    assert (Path(pkg["package_dir"]) / "c_a.zip").is_file()

    # Verificar rename dentro del zip de capa
    with zipfile.ZipFile(Path(pkg["package_dir"]) / "c_a.zip", "r") as zf:
        names = zf.namelist()
        assert "c_a.shp" in names
        assert "c_a.dbf" in names

    deleted = delete_staging(upc="794551163061", include_packages=True)
    assert deleted["ok"] is True
    assert deleted["status"] == "deleted"
    assert not art.exists()
    assert not Path(pkg["package_dir"]).exists()


def test_profile_roundtrip(tmp_path: Path, monkeypatch):
    from inegi_watcher import profile as prof

    path = tmp_path / "inegi_watcher.json"
    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)

    data = prof.default_profile()
    data["cve_ent"] = "12"
    data["slug"] = "guerrero"
    saved = prof.save_profile(data)
    assert path.is_file()
    loaded = prof.load_profile()
    assert loaded["cve_ent"] == "12"
    assert loaded["slug"] == "guerrero"
    assert saved["source_key"] == "marco_geoestadistico"


def test_run_dry_run_disabled(tmp_path: Path, monkeypatch):
    from inegi_watcher import profile as prof
    from inegi_watcher.service import run_dry_run

    path = tmp_path / "inegi_watcher.json"
    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)
    data = prof.default_profile()
    data["enabled"] = False
    prof.save_profile(data)

    out = run_dry_run(force=False)
    assert out.get("skipped") is True
    assert out.get("status") == "disabled"
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded.get("last_run", {}).get("status") == "disabled"


def test_resolve_package_dir_and_manifest(tmp_path: Path, monkeypatch):
    from inegi_watcher import adapt as ad
    from inegi_watcher import download as dl
    from inegi_watcher.deliver import (
        deliver_local_package,
        load_local_manifest,
        resolve_package_dir,
    )

    root = tmp_path / "staging"
    monkeypatch.setattr(dl, "staging_root", lambda *_a, **_k: root)
    monkeypatch.setattr(ad, "staging_root", lambda *_a, **_k: root)
    pkg = root / "packages" / "mg-2025-12-794551163061"
    pkg.mkdir(parents=True)
    man = {
        "package_id": "mg-2025-12-794551163061",
        "items": [
            {
                "amigo_key": "c_a",
                "file": "c_a.zip",
                "edition_label": "Marco 2025",
                "reference_period": "2025",
            }
        ],
    }
    (pkg / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    (pkg / "c_a.zip").write_bytes(b"PK\x03\x04fake")

    resolved = resolve_package_dir(package_id="mg-2025-12-794551163061")
    assert resolved == pkg.resolve()
    loaded = load_local_manifest(resolved)
    assert loaded["package_id"] == "mg-2025-12-794551163061"
    assert len(loaded["items"]) == 1

    with pytest.raises(ValueError, match="CONFIRM_REQUIRED"):
        deliver_local_package(package_id="mg-2025-12-794551163061", confirm=False)


def test_supabase_remote_inactive_by_default(monkeypatch):
    from amigo_inbox import client as inbox_client

    monkeypatch.delenv("AMIGO_INBOX_SUPABASE_ACTIVE", raising=False)
    monkeypatch.setenv("AMIGO_INBOX_SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("AMIGO_INBOX_SUPABASE_SERVICE_KEY", "secret")
    assert inbox_client.supabase_remote_active() is False
    cfg = inbox_client.config_status()
    assert cfg["mode"] == "local"
    assert cfg["supabase_active"] is False
    rows, err = inbox_client.fetch_packages(limit=10)
    assert err is None
    assert rows == []
    settings, serr = inbox_client.fetch_settings()
    assert serr is None
    assert settings.get("source") == "local"


def test_calendar_window_december_and_cdmx_format():
    from datetime import datetime, timezone

    from inegi_watcher.timeutil import format_cdmx, to_cdmx
    from inegi_watcher.worker import calendar_window, in_calendar_window

    start, end = calendar_window(
        {"schedule_month": 12, "schedule_day": 1, "schedule_window_days": 21},
        year=2026,
    )
    assert start.isoformat() == "2026-12-01"
    assert end.isoformat() == "2026-12-21"

    # 17:06 UTC → 11:06 CDMX (UTC−6)
    utc = datetime(2026, 11, 25, 17, 6, 16, tzinfo=timezone.utc)
    local = to_cdmx(utc)
    assert local.hour == 11
    assert local.minute == 6
    text = format_cdmx("2026-11-25T17:06:16Z")
    assert "11:06:16" in text
    assert "CDMX" in text

    mid = in_calendar_window(
        {
            "schedule_month": 12,
            "schedule_day": 1,
            "schedule_window_days": 21,
            "schedule_hour_local": 6,
        },
        when=datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc),
    )
    assert mid["active"] is True
    assert mid["should_run"] is True


def test_sources_registry_and_dcah_layer_map():
    from inegi_watcher.context import source_context
    from inegi_watcher.shp_map import resolve_shp_stem, visor_layers
    from inegi_watcher.sources import list_sources, normalize_source_id, package_prefix, pipeline_kind

    ids = {s["source_id"] for s in list_sources()}
    assert "marco_geoestadistico" in ids
    assert "colonias_dcah" in ids
    assert "localidades_ageeml" in ids
    assert "denue" in ids
    assert normalize_source_id("dcah") == "colonias_dcah"
    assert normalize_source_id("ageeml") == "localidades_ageeml"
    assert normalize_source_id("c_loc_punto") == "localidades_ageeml"
    assert normalize_source_id("c_denue") == "denue"
    assert package_prefix("colonias_dcah") == "dcah"
    assert package_prefix("localidades_ageeml") == "ageeml"
    assert package_prefix("denue") == "denue"
    assert pipeline_kind("localidades_ageeml") == "ageeml"
    assert pipeline_kind("denue") == "denue"

    with source_context("colonias_dcah"):
        m = resolve_shp_stem("12as", "12")
        assert m is not None
        assert m["amigo_key"] == "c_col_ase"
        assert m["target"] == "visor"
        assert {r["amigo_key"] for r in visor_layers("12")} == {"c_col_ase"}

    # MGN sigue resolviendo sin contexto DCAH
    with source_context("marco_geoestadistico"):
        assert resolve_shp_stem("12a", "12")["amigo_key"] == "c_a"
        assert resolve_shp_stem("12as", "12") is None


def test_default_profile_per_source():
    from inegi_watcher.profile import default_profile

    mg = default_profile("marco_geoestadistico")
    assert mg["api_tema"] == "213"
    assert "marcogeo" in mg["state_zip_url_template"]
    dcah = default_profile("colonias_dcah")
    assert dcah["source_id"] == "colonias_dcah"
    assert "dcah" in (dcah.get("catalog_url") or "")
    assert "c_col_ase" not in str(mg.get("source_key"))
    age = default_profile("localidades_ageeml")
    assert age["source_id"] == "localidades_ageeml"
    assert age["pipeline_kind"] == "ageeml"
    assert age["cve_ent"] == ""
    assert "ageeml" in (age.get("catalog_url") or "")
    den = default_profile("denue")
    assert den["source_id"] == "denue"
    assert den["pipeline_kind"] == "denue"
    assert "denue_{cve_ent}_shp.zip" in (den.get("state_zip_url_template") or "")
    assert den["cve_ent"] == ""
    aps = default_profile("agua_saneamiento")
    assert aps["source_id"] == "agua_saneamiento"
    assert aps["pipeline_kind"] == "aps"
    assert aps["latest_require_title_year_match"] is False
    assert "servicio_aguas_saneamiento/{upc}_s.zip" in (
        aps.get("state_zip_url_template") or ""
    )
    assert aps["cve_ent"] == ""
    rsu = default_profile("residuos_solidos")
    assert rsu["source_id"] == "residuos_solidos"
    assert rsu["pipeline_kind"] == "rsu"
    assert "residuos_solidos_urbanos/{upc}_s.zip" in (
        rsu.get("state_zip_url_template") or ""
    )
    from inegi_watcher.rsu_adapt import resolve_tipo_from_stem as rsu_tipo

    assert (
        rsu_tipo("rsu_2023_sitio_disposicion")
        == "Sitio de disposición final de residuos"
    )
    assert (
        rsu_tipo("rsu_2023_prestador_residuos")
        == "Prestador de Servicio de recolección de residuos"
    )
    cl = default_profile("clues")
    assert cl["source_id"] == "clues"
    assert cl["pipeline_kind"] == "clues"
    assert cl["scrape_mode"] == "clues"
    assert "clues_gobmx" in (cl.get("catalog_url") or "")
    assert "BAJA" in (cl.get("exclude_ultimo_movimiento") or [])
    from inegi_watcher.clues_fetch import parse_clues_url_meta
    from inegi_watcher.clues_adapt import EXCEL_TO_DB, TABLE_ATTR_COLUMNS, _norm_header

    meta = parse_clues_url_meta(
        "http://gobi.salud.gob.mx/gobi/catalogos/catalogosmaestros/"
        "ESTABLECIMIENTO_SALUD_202610.xlsx?V=2026.11.11"
    )
    assert meta["yyyymm"] == "202610"
    assert meta["version_param"] == "2026.11.11"
    assert meta["edition"] == "202610"
    assert EXCEL_TO_DB[_norm_header("CLAVE DE LA ENTIDAD")] == "cve_ent"
    assert EXCEL_TO_DB[_norm_header("ULTIMO MOVIMIENTO")] == "ultmov"
    assert EXCEL_TO_DB[_norm_header("LONGITUD")] == "x"
    assert EXCEL_TO_DB[_norm_header("LATITUD")] == "y"
    # Equivalencias del docto de mapeo (variantes cortas)
    assert EXCEL_TO_DB[_norm_header("CLAVE INSTITUCION")] == "cve_inst"
    assert EXCEL_TO_DB[_norm_header("TELEFONO DE LA UNIDAD")] == "tel_esta1"
    assert EXCEL_TO_DB[_norm_header("CLAVE TIPO VIALIDAD")] == "cve_vial"
    assert EXCEL_TO_DB[_norm_header("NOMBRE INSTITUCION ADMINISTRADORA")] == "nom_insadm"
    # Headers reales del XLSX 202610 (antes en unmapped_headers)
    assert EXCEL_TO_DB[_norm_header("ENTIDAD")] == "ent"
    assert EXCEL_TO_DB[_norm_header("CLAVE DEL TIPO ESTABLECIMIENTO")] == "cve_tipoes"
    assert EXCEL_TO_DB[_norm_header("TELEFONO 1 DEL ESTABLECIMIENTO")] == "tel_esta1"
    assert EXCEL_TO_DB[_norm_header("CLAVE DE LA INS ADM")] == "cve_insadm"
    assert EXCEL_TO_DB[_norm_header("FECHA EFECTIVA DE BAJA")] == "fecha_baja"
    assert EXCEL_TO_DB[_norm_header("UNIDAD MOVIL TIPO")] == "unimov_tip"
    assert EXCEL_TO_DB[_norm_header("UNIDAD MOVIL TIPOLOGIA")] == "unimovil_t"
    assert "nom_insadm" in TABLE_ATTR_COLUMNS
    assert "fecha_baja" in TABLE_ATTR_COLUMNS
    assert "cvegeo" not in TABLE_ATTR_COLUMNS  # no existe en geo.c_clues
    assert len(TABLE_ATTR_COLUMNS) == 68  # attrs de tabla sin gid/the_geom
    from inegi_watcher.clues_adapt import _build_header_map, _empty_table_props

    sample_headers = [
        "CLUES",
        "CLAVE DE LA INSTITUCION",
        "NOMBRE DE LA INSTITUCION",
        "CLAVE DE LA ENTIDAD",
        "NOMBRE DE LA ENTIDAD",
        "CLAVE DEL MUNICIPIO",
        "NOMBRE DEL MUNICIPIO",
        "CLAVE DE LA LOCALIDAD",
        "NOMBRE DE LA LOCALIDAD",
        "CLAVE DE LA JURISDICCION",
        "NOMBRE DE LA JURISDICCION",
        "CLAVE DE TIPO ESTABLECIMIENTO",
        "NOMBRE DE TIPO ESTABLECIMIENTO",
        "CLAVE DE TIPOLOGIA",
        "NOMBRE DE TIPOLOGIA",
        "CLAVE DE SUBTIPOLOGIA",
        "NOMBRE DE SUBTIPOLOGIA",
        "NOMBRE DE LA UNIDAD",
        "NOMBRE COMERCIAL",
        "CLAVE TIPO VIALIDAD",
        "TIPO VIALIDAD",
        "VIALIDAD",
        "NUMERO EXTERIOR",
        "NUMERO INTERIOR",
        "CLAVE TIPO ASENTAMIENTO",
        "TIPO ASENTAMIENTO",
        "ASENTAMIENTO",
        "CODIGO POSTAL",
        "REFERENCIA DOMICILIO",
        "CLAVE DE ESTATUS DE OPERACION",
        "NOMBRE DE ESTATUS DE OPERACION",
        "RFC DE LA UNIDAD",
        "TELEFONO DE LA UNIDAD",
        "EXTENSION DE LA UNIDAD",
        "TELEFONO 2 DE LA UNIDAD",
        "EXTENSION 2 DE LA UNIDAD",
        "FECHA DE CONSTRUCCION",
        "FECHA DE INICIO DE OPERACION",
        "CLAVE UNIDAD MOVIL",
        "NOMBRE UNIDAD MOVIL",
        "ESTABLECIMIENTO UNIDAD MOVIL",
        "MODELO UNIDAD MOVIL",
        "CLAVE PROGRAMA UNIDAD MOVIL",
        "PROGRAMA UNIDAD MOVIL",
        "CLAVE TIPO UNIDAD MOVIL",
        "TIPO UNIDAD MOVIL",
        "CLAVE TIPOLOGIA UNIDAD MOVIL",
        "TIPOLOGIA UNIDAD MOVIL",
        "CLAVE INSTITUCION ADMINISTRADORA",
        "NOMBRE INSTITUCION ADMINISTRADORA",
        "CLAVE NIVEL DE ATENCION",
        "NIVEL DE ATENCION",
        "CLAVE ESTRATO UNIDAD",
        "ESTRATO UNIDAD",
        "CLAVE TIPO OBRA",
        "TIPO OBRA",
        "CLAVE PROPIEDAD DEL INMUEBLE",
        "PROPIEDAD DEL INMUEBLE",
        "OBSERVACIONES DE REGISTRO",
        "CLAVE ULTIMO MOVIMIENTO",
        "ULTIMO MOVIMIENTO",
        "FECHA DE ULTIMO MOVIMIENTO",
        "COMENTARIO DE VALIDACION",
        "CLAVE MOTIVO DE BAJA",
        "MOTIVO DE BAJA",
        "FECHA DE BAJA",
        "LATITUD",
        "LONGITUD",
    ]
    hmap = _build_header_map(sample_headers)
    assert len(set(hmap.values())) == 68
    empty = _empty_table_props()
    assert len(empty) == 68
    assert empty["ent"] == ""
    assert empty["mun"] == ""


def test_aps_tipo_from_stem_and_normalize():
    from inegi_watcher.aps_adapt import normalize_feature_props, resolve_tipo_from_stem

    assert resolve_tipo_from_stem("aps_2023_punto_descarga") == "Punto de descarga"
    assert (
        resolve_tipo_from_stem("aps_2023_obra_toma")
        == "Obra de toma para la captación de agua"
    )
    assert (
        resolve_tipo_from_stem("aps_2023_prestador_agua")
        == "Prestador de Servicio de agua potable"
    )
    assert (
        resolve_tipo_from_stem("aps_2023_planta_potabilizadora")
        == "Planta de potabilización"
    )
    assert (
        resolve_tipo_from_stem("aps_2023_tratamiento_agua") == "Planta de tratamiento"
    )
    ok = normalize_feature_props(
        {"CVE_ENT": "12", "CVE_MUN": "029", "CVE_GEO": "12029AR", "NOM_TIPO": "X"},
        tipo="Punto de descarga",
        cve_ent="12",
    )
    assert ok is not None
    assert ok["cve_ent"] == "12"
    assert ok["cve_mun"] == "029"
    assert ok["cvegeo"] == "12029AR"
    assert ok["tipo"] == "Punto de descarga"
    assert ok["nom_tipo"] == "X"
    # Producto 2025: campo origen «nombre» → nom_tipo
    from_nombre = normalize_feature_props(
        {"cve_ent": "12", "cve_mun": "001", "nombre": "AGOSTADERITO"},
        tipo="Obra de toma para la captación de agua",
        cve_ent="12",
    )
    assert from_nombre is not None
    assert from_nombre["nom_tipo"] == "AGOSTADERITO"
    assert (
        normalize_feature_props(
            {"CVE_ENT": "17", "CVE_MUN": "001"},
            tipo="Punto de descarga",
            cve_ent="12",
        )
        is None
    )


def test_denue_fingerprint_and_package(tmp_path, monkeypatch):
    import io
    import zipfile

    from inegi_watcher.context import source_context
    from inegi_watcher.denue_adapt import package_denue_c_denue
    from inegi_watcher.denue_fetch import (
        calendar_edition_candidates,
        fingerprint_upc,
        is_denue_release_edition,
        list_denue_edition_items,
        parse_edition_label,
        resolve_denue_edition,
    )
    from inegi_watcher.profile import default_profile

    assert fingerprint_upc(
        content_length=123,
        etag='"abc"',
        last_modified="Wed, 25 Nov 2026 12:00:00 GMT",
        edition="2026/11",
    ).startswith("denue@")
    assert parse_edition_label("11/2026") == "2026/11"
    assert parse_edition_label("2026/11") == "2026/11"
    assert is_denue_release_edition("2026/11") is True
    assert is_denue_release_edition("2026/01") is False
    assert "2026/11" in calendar_edition_candidates(
        now=__import__("datetime").datetime(2026, 11, 25, tzinfo=__import__("datetime").timezone.utc)
    )
    # Hint válido solo si no hay boletín más nuevo (mock sin boletín)
    monkeypatch.setattr(
        "inegi_watcher.denue_fetch.detect_latest_edition_via_boletin",
        lambda *a, **k: {"ok": False, "edition": None, "source": "boletin", "probed": []},
    )
    hinted = resolve_denue_edition({"denue_edition_hint": "2026/11"})
    assert hinted["edition"] == "2026/11"
    assert hinted["source"] == "hint"
    # Hint CDN 2026/01 se ignora → calendario
    bad = resolve_denue_edition({"denue_edition_hint": "2026/01"})
    assert bad["edition"] != "2026/01"
    assert bad["source"] in ("calendar", "boletin")
    # Boletín gana sobre hint más viejo
    monkeypatch.setattr(
        "inegi_watcher.denue_fetch.detect_latest_edition_via_boletin",
        lambda *a, **k: {
            "ok": True,
            "edition": "2026/11",
            "boletin_url": "x",
            "source": "boletin",
            "probed": [],
        },
    )
    over = resolve_denue_edition({"denue_edition_hint": "2026/05"})
    assert over["edition"] == "2026/11"
    assert over["source"] == "boletin"
    # Listado: hint basura no deja Latest=no en todas
    listed = list_denue_edition_items(
        latest_edition="2026/01",
        zip_url="https://example/denue_12_shp.zip",
        fingerprint="denue@abc",
    )
    assert any(it.get("latest_eligible") for it in listed)
    assert listed[0]["edition"] == "2026/11"
    assert listed[0]["latest_eligible"] is True

    # ZIP mínimo con stem denue_inegi_12_
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("conjunto/denue_inegi_12_.shp", b"shp")
        zf.writestr("conjunto/denue_inegi_12_.shx", b"shx")
        zf.writestr("conjunto/denue_inegi_12_.dbf", b"dbf")
        zf.writestr("conjunto/denue_inegi_12_.prj", b"prj")
    zip_bytes = buf.getvalue()
    staging = tmp_path / "denue" / "staging" / "denue" / "12_guerrero"
    staging.mkdir(parents=True)
    src = staging / "12_guerrero_denue_shp.zip"
    src.write_bytes(zip_bytes)

    monkeypatch.setenv("INEGI_WATCHER_STAGING_DIR", str(tmp_path / "denue" / "staging"))
    profile = default_profile("denue")
    profile.update(cve_ent="12", slug="guerrero")
    profile["last_download"] = {
        "path": str(src),
        "upc": "denue123",
        "edition": "2026/11",
        "status": "uploaded",
    }

    with source_context("denue"):
        from inegi_watcher import denue_adapt, denue_fetch

        monkeypatch.setattr(denue_fetch, "load_profile", lambda *a, **k: profile)
        monkeypatch.setattr(denue_adapt, "load_profile", lambda *a, **k: profile)
        monkeypatch.setattr(denue_adapt, "save_profile", lambda *a, **k: None)
        monkeypatch.setattr(
            denue_adapt,
            "staging_root",
            lambda *a, **k: tmp_path / "denue" / "staging",
        )
        monkeypatch.setattr(
            denue_fetch,
            "latest_denue_zip_path",
            lambda *a, **k: src,
        )
        monkeypatch.setattr(
            denue_adapt,
            "latest_denue_zip_paths",
            lambda *a, **k: [src],
        )
        out = package_denue_c_denue(force=True)
    assert out.get("ok") is True
    assert out.get("package_id", "").startswith("denue-")
    pkg = tmp_path / "denue" / "staging" / "packages" / out["package_id"] / "c_denue.zip"
    assert pkg.is_file()
    with zipfile.ZipFile(pkg, "r") as zf:
        names = {n.lower() for n in zf.namelist()}
    assert "c_denue.shp" in names


def test_ageeml_normalize_ambito_and_map_row():
    from inegi_watcher.ageeml_adapt import _map_row
    from inegi_watcher.ageeml_fetch import normalize_ambito

    assert normalize_ambito("Urbano") == "U"
    assert normalize_ambito("R") == "R"
    row = _map_row(
        {
            "CVE_ENT": "12",
            "CVE_MUN": "1",
            "CVE_LOC": "1",
            "NOM_LOC": "Acapulco de Juárez",
            "AMBITO": "U",
            "LAT_DECIMAL": "16.85",
            "LON_DECIMAL": "-99.88",
        }
    )
    assert row is not None
    assert row["cvegeo"] == "120010001"
    assert row["cve_ent"] == "12"
    assert row["cve_mun"] == "001"
    assert row["cve_loc"] == "0001"
    assert row["nomgeo"].startswith("Acapulco")
    assert row["ambito"] == "U"
    assert abs(row["lat"] - 16.85) < 1e-6
    assert abs(row["lon"] + 99.88) < 1e-6
    assert _map_row({"NOM_LOC": "X", "LAT_DECIMAL": "0", "LON_DECIMAL": "0"}) is None


def test_ageeml_load_csv_filters_ent(tmp_path: Path):
    from inegi_watcher.ageeml_adapt import load_normalized_rows

    csv_path = tmp_path / "locs.csv"
    csv_path.write_text(
        "cve_ent,cve_mun,cve_loc,nomgeo,ambito,latitud,longitud\n"
        "12,001,0001,Uno,U,17.1,-99.5\n"
        "17,002,0002,Otro,R,18.1,-99.2\n"
        "12,029,0001,Dos,R,16.7,-98.4\n",
        encoding="utf-8",
    )
    rows, meta = load_normalized_rows(csv_path, cve_ent="12")
    assert meta["kept"] == 2
    assert meta["source_rows"] == 3
    assert all(r["cve_ent"] == "12" for r in rows)
    assert {r["nomgeo"] for r in rows} == {"Uno", "Dos"}


def test_ageeml_package_from_csv(tmp_path: Path, monkeypatch):
    from inegi_watcher import ageeml_adapt as adapt
    from inegi_watcher import ageeml_fetch as fetch
    from inegi_watcher import download as dl
    from inegi_watcher.context import source_context
    from inegi_watcher.profile import default_profile

    staging = tmp_path / "localidades_ageeml" / "staging"
    staging.mkdir(parents=True)
    monkeypatch.setattr(dl, "staging_root", lambda *_a, **_k: staging)
    monkeypatch.setattr(adapt, "staging_root", lambda *_a, **_k: staging)
    monkeypatch.setattr(fetch, "staging_root", lambda *_a, **_k: staging)

    def _fake_shp(rows, dest_dir, stem="c_loc_punto"):
        dest_dir.mkdir(parents=True, exist_ok=True)
        shp = dest_dir / f"{stem}.shp"
        for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
            (dest_dir / f"{stem}{ext}").write_bytes(b"PK" if ext == ".shp" else b"x")
        assert len(rows) == 2
        return shp

    monkeypatch.setattr(adapt, "_write_point_shp", _fake_shp)

    tab_dir = staging / "ageeml" / "12_guerrero"
    tab_dir.mkdir(parents=True)
    csv_path = tab_dir / "localidades_12_test.csv"
    csv_path.write_text(
        "cvegeo,cve_ent,cve_mun,cve_loc,nomgeo,ambito,latitud,longitud\n"
        "120010001,12,001,0001,Loc A,U,17.55,-99.50\n"
        "120290001,12,029,0001,Loc B,R,16.70,-98.40\n",
        encoding="utf-8",
    )

    profile = default_profile("localidades_ageeml")
    profile.update(cve_ent="12", slug="guerrero")
    profile["last_download"] = {"path": str(csv_path), "status": "downloaded"}
    profile["last_run"] = {
        "latest": {"corte": "01/07/2025", "edition": "01/07/2025", "title": "t"}
    }
    monkeypatch.setattr(adapt, "load_profile", lambda *_a, **_k: profile)
    monkeypatch.setattr(adapt, "save_profile", lambda p, **_k: p)
    monkeypatch.setattr(fetch, "load_profile", lambda *_a, **_k: profile)

    with source_context("localidades_ageeml"):
        result = adapt.package_ageeml_loc_punto(force=True)

    assert result.get("ok") is True, result
    assert result.get("status") == "packaged"
    pkg_dir = Path(result["package_dir"])
    assert (pkg_dir / "c_loc_punto.zip").is_file()
    assert (pkg_dir / "manifest.json").is_file()
    assert "ageeml-" in str(result.get("package_id") or "")
    man = __import__("json").loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    assert man["items"][0]["amigo_key"] == "c_loc_punto"
    assert man.get("post_apply") == "municipio_conteos"


def test_promote_last_known_after_deliver_ageeml():
    from inegi_watcher.deliver import _promote_last_known_after_deliver

    profile = {
        "last_run": {
            "status": "new_edition",
            "is_new": True,
            "latest": {
                "corte": "01/10/2026",
                "published": "17/11/2026",
                "edition": "01/10/2026",
                "title": "Catálogo AGEEML",
                "upc": None,
            },
        },
        "last_known": {"corte": None, "edition": None, "upc": None},
    }
    known = _promote_last_known_after_deliver(
        profile,
        manifest={"source": {"corte": "01/10/2026", "edition": "01/10/2026"}},
    )
    assert known is not None
    assert known["corte"] == "01/10/2026"
    assert profile["last_known"]["corte"] == "01/10/2026"
    assert profile["last_run"]["is_new"] is False
    assert profile["last_run"]["status"] == "ok"


def test_promote_last_known_after_deliver_mgn_upc():
    from inegi_watcher.deliver import _promote_last_known_after_deliver

    profile = {
        "last_run": {
            "status": "new_edition",
            "is_new": True,
            "latest": {
                "upc": "794551163061",
                "edition": "2025",
                "title": "Marco Geoestadístico 2025",
            },
        },
        "last_known": {},
    }
    known = _promote_last_known_after_deliver(profile, manifest={"source": {}})
    assert known["upc"] == "794551163061"
    assert profile["last_known"]["upc"] == "794551163061"
    assert profile["last_run"]["is_new"] is False


def test_ageeml_dry_run_corte_novelty(monkeypatch):
    from inegi_watcher import ageeml_fetch as fetch
    from inegi_watcher.context import source_context
    from inegi_watcher.profile import default_profile

    profile = default_profile("localidades_ageeml")
    profile["last_known"] = {
        "corte": "01/01/2024",
        "edition": "01/01/2024",
        "title": "old",
    }
    saved = {}

    def _save(p, **_k):
        saved["p"] = p
        return p

    monkeypatch.setattr(fetch, "load_profile", lambda *_a, **_k: profile)
    monkeypatch.setattr(fetch, "save_profile", _save)
    monkeypatch.setattr(
        fetch,
        "fetch_corte_meta",
        lambda *_a, **_k: {
            "ok": True,
            "corte": "01/07/2025",
            "published": "17/11/2025",
            "title": "Catálogo AGEEML localidades (corte 01/07/2025)",
            "message": "Corte AGEEML más reciente: 01/07/2025",
            "fetch_url": "https://example/corte",
            "http_status": 200,
        },
    )

    with source_context("localidades_ageeml"):
        out = fetch.run_ageeml_dry_run(force=True, accept_latest=False)
    assert out["ok"] is True
    assert out["status"] == "new_edition"
    assert out["comparison"]["is_new"] is True
    assert out["comparison"]["latest"]["corte"] == "01/07/2025"

    with source_context("localidades_ageeml"):
        accepted = fetch.run_ageeml_dry_run(force=True, accept_latest=True)
    assert accepted["comparison"]["is_new"] is False
    assert saved["p"]["last_known"]["corte"] == "01/07/2025"
