"""P2 — Draft / Preview / Publish store (sin PostGIS; templates en tmp)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

REAL_TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


@pytest.fixture()
def isolated_carto_dirs(tmp_path, monkeypatch):
    from cartography_engine import config as carto_config

    templates_dir = tmp_path / "templates"
    store_dir = tmp_path / "store"
    factory_dir = tmp_path / "factory"
    templates_dir.mkdir()
    store_dir.mkdir()
    factory_dir.mkdir()
    # Solo croquis_municipal (+ demo opcional)
    shutil.copy(
        REAL_TEMPLATES / "croquis_municipal.json",
        templates_dir / "croquis_municipal.json",
    )
    monkeypatch.setenv("CARTOGRAPHY_TEMPLATES_DIR", str(templates_dir))
    monkeypatch.setenv("CARTOGRAPHY_PRODUCT_STORE_DIR", str(store_dir))
    monkeypatch.setenv("CARTOGRAPHY_FACTORY_TEMPLATES_DIR", str(factory_dir))
    carto_config.get_cartography_settings.cache_clear()
    yield {
        "templates_dir": templates_dir,
        "store_dir": store_dir,
        "factory_dir": factory_dir,
    }
    carto_config.get_cartography_settings.cache_clear()


def test_registry_phase_p2():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_draft_does_not_touch_active(isolated_carto_dirs):
    from cartography_engine.product_store import (
        get_or_create_draft,
        load_active_template,
        save_draft,
    )

    active_before = load_active_template("croquis_municipal")
    draft_pack = get_or_create_draft("croquis_municipal")
    assert draft_pack["source"] == "active_clone"
    tpl = dict(draft_pack["template"])
    tpl["title"] = "DRAFT TITLE P2"
    saved = save_draft("croquis_municipal", tpl, comment="test draft")
    assert saved["ok"] is True
    assert saved["meta"]["has_draft"] is True

    active_after = load_active_template("croquis_municipal")
    assert active_after.get("title") == active_before.get("title")
    assert active_after.get("title") != "DRAFT TITLE P2"


def test_publish_versions_and_restore(isolated_carto_dirs):
    from cartography_engine.product_store import (
        get_or_create_draft,
        list_versions,
        load_active_template,
        publish_draft,
        restore_version,
        save_draft,
    )

    original_title = load_active_template("croquis_municipal").get("title")
    tpl = dict(get_or_create_draft("croquis_municipal")["template"])
    tpl["title"] = "PUBLISHED TITLE P2"
    save_draft("croquis_municipal", tpl, comment="ready")
    pub = publish_draft("croquis_municipal", comment="first publish", user="test")
    assert pub["ok"] is True
    assert pub["published_version"] >= 2
    assert load_active_template("croquis_municipal").get("title") == "PUBLISHED TITLE P2"
    assert not (isolated_carto_dirs["store_dir"] / "croquis_municipal" / "draft.json").is_file()

    versions = list_versions("croquis_municipal")["versions"]
    assert len(versions) >= 2
    baseline = min(v["version"] for v in versions)

    # Restore baseline as draft only
    restored = restore_version(
        "croquis_municipal",
        baseline,
        as_draft=True,
        comment="rollback draft",
        user="test",
    )
    assert restored["ok"] is True
    assert restored["meta"]["has_draft"] is True
    # Active sigue siendo el publicado
    assert load_active_template("croquis_municipal").get("title") == "PUBLISHED TITLE P2"

    # Restore baseline publishing (nueva versión)
    pub2 = restore_version(
        "croquis_municipal",
        baseline,
        as_draft=False,
        comment="rollback publish",
        user="test",
    )
    assert pub2["ok"] is True
    assert load_active_template("croquis_municipal").get("title") == original_title


def test_save_draft_rejects_bad_schema(isolated_carto_dirs):
    from cartography_engine.models import CartographyError
    from cartography_engine.product_store import get_or_create_draft, save_draft

    tpl = dict(get_or_create_draft("croquis_municipal")["template"])
    tpl["layers"] = [
        {"id": "bad", "table": "no.existe", "symbol": {"type": "line"}},
    ]
    with pytest.raises(CartographyError) as ei:
        save_draft("croquis_municipal", tpl)
    assert ei.value.code == "TEMPLATE_SCHEMA_INVALID"


def test_generate_override_does_not_require_disk_draft(isolated_carto_dirs):
    from cartography_engine.models import GenerateMapRequest
    from cartography_engine.product_store import load_active_template
    from cartography_engine.services import generate_map

    tpl = load_active_template("croquis_municipal")
    tpl = dict(tpl)
    tpl["title"] = "OVERRIDE ONLY"
    # demo path would need PostGIS for croquis; use validate path only via schema on override
    # For full generate without PostGIS, use demo_blank by copying it
    shutil.copy(
        REAL_TEMPLATES / "demo_blank.json",
        isolated_carto_dirs["templates_dir"] / "demo_blank.json",
    )
    from cartography_engine import config as carto_config

    carto_config.get_cartography_settings.cache_clear()
    demo = json.loads(
        (isolated_carto_dirs["templates_dir"] / "demo_blank.json").read_text(
            encoding="utf-8"
        )
    )
    demo["title"] = "Preview Override Demo"
    pdf, name, media = generate_map(
        GenerateMapRequest(template_id="demo_blank", format="pdf"),
        template_override=demo,
    )
    assert media == "application/pdf"
    assert pdf.startswith(b"%PDF")
    # Disk active unchanged
    disk = json.loads(
        (isolated_carto_dirs["templates_dir"] / "demo_blank.json").read_text(
            encoding="utf-8"
        )
    )
    assert disk.get("title") != "Preview Override Demo"


def test_restore_factory_to_draft(isolated_carto_dirs):
    from cartography_engine.product_store import (
        ensure_factory_baseline,
        get_or_create_draft,
        load_active_template,
        load_factory_template,
        restore_to_factory,
        save_draft,
    )

    ensure_factory_baseline("croquis_municipal")
    factory_title = load_factory_template("croquis_municipal").get("title")
    tpl = dict(get_or_create_draft("croquis_municipal")["template"])
    tpl["title"] = "CHANGED TITLE"
    save_draft("croquis_municipal", tpl)
    restored = restore_to_factory("croquis_municipal", as_draft=True, user="test")
    assert restored["ok"] is True
    assert restored["template"].get("title") == factory_title
    # Active intacto
    assert load_active_template("croquis_municipal").get("title") == factory_title


def test_list_products_summary(isolated_carto_dirs):
    from cartography_engine.product_store import list_products_store_summary

    products = list_products_store_summary()
    keys = {p["product_key"] for p in products}
    assert "croquis_municipal" in keys
    assert "plano_localidad" in keys
