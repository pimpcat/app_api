"""P6 — Custom Product Builder (clone aislado; sin PostGIS)."""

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
def isolated_custom_dirs(tmp_path, monkeypatch):
    from cartography_engine import config as carto_config

    templates_dir = tmp_path / "templates"
    products_store = tmp_path / "store" / "products"
    factory_dir = tmp_path / "factory"
    templates_dir.mkdir()
    products_store.mkdir(parents=True)
    factory_dir.mkdir()
    shutil.copy(
        REAL_TEMPLATES / "croquis_municipal.json",
        templates_dir / "croquis_municipal.json",
    )
    monkeypatch.setenv("CARTOGRAPHY_TEMPLATES_DIR", str(templates_dir))
    monkeypatch.setenv("CARTOGRAPHY_PRODUCT_STORE_DIR", str(products_store))
    monkeypatch.setenv("CARTOGRAPHY_FACTORY_TEMPLATES_DIR", str(factory_dir))
    carto_config.get_cartography_settings.cache_clear()
    yield {
        "templates_dir": templates_dir,
        "products_store": products_store,
        "custom_root": tmp_path / "store" / "custom",
    }
    carto_config.get_cartography_settings.cache_clear()


def test_registry_phase_p6():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_clone_does_not_touch_official(isolated_custom_dirs):
    from cartography_engine.custom_products import clone_from_official, list_custom_products
    from cartography_engine.product_store import load_active_template

    before = load_active_template("croquis_municipal")
    title_before = before.get("title")

    result = clone_from_official(
        "croquis_municipal",
        name="Mi croquis prueba",
        custom_id="custom_croquis_test",
    )
    assert result["ok"] is True
    assert result["meta"]["custom_id"] == "custom_croquis_test"
    assert result["template"]["custom"] is True
    assert result["template"]["cloned_from"]["template_id"] == "croquis_municipal"
    assert result["template"]["product"] == "croquis_municipal"

    after = load_active_template("croquis_municipal")
    assert after.get("title") == title_before
    # Official templates dir unchanged (no custom_ file there)
    assert not (isolated_custom_dirs["templates_dir"] / "custom_croquis_test.json").exists()
    customs = list_custom_products()
    assert any(c["custom_id"] == "custom_croquis_test" for c in customs)


def test_publish_custom_isolated(isolated_custom_dirs):
    from cartography_engine.custom_products import (
        clone_from_official,
        load_custom_template_for_generate,
        publish_custom,
        save_custom_draft,
    )
    from cartography_engine.product_store import load_active_template

    clone_from_official(
        "croquis_municipal", custom_id="custom_pub_iso", name="Pub iso"
    )
    draft = load_custom_template_for_generate("custom_pub_iso", prefer_draft=True)
    draft["title"] = "CUSTOM PUBLISHED TITLE"
    save_custom_draft("custom_pub_iso", draft, comment="edit")
    pub = publish_custom("custom_pub_iso", comment="go live custom")
    assert pub["ok"] is True
    assert pub["meta"]["has_active"] is True
    assert pub["meta"]["has_draft"] is False

    active_custom = load_custom_template_for_generate(
        "custom_pub_iso", prefer_draft=False
    )
    assert active_custom["title"] == "CUSTOM PUBLISHED TITLE"

    official = load_active_template("croquis_municipal")
    assert official.get("title") != "CUSTOM PUBLISHED TITLE"
    assert not (isolated_custom_dirs["templates_dir"] / "custom_pub_iso.json").exists()


def test_delete_and_reserved_id(isolated_custom_dirs):
    from cartography_engine.custom_products import (
        clone_from_official,
        delete_custom,
        list_custom_products,
    )
    from cartography_engine.models import CartographyError

    clone_from_official("croquis_municipal", custom_id="custom_to_delete")
    assert any(c["custom_id"] == "custom_to_delete" for c in list_custom_products())
    delete_custom("custom_to_delete")
    assert not any(c["custom_id"] == "custom_to_delete" for c in list_custom_products())

    with pytest.raises(CartographyError) as ei:
        clone_from_official("croquis_municipal", custom_id="croquis_municipal")
    assert ei.value.code == "INVALID_CUSTOM_ID"


def test_dispatch_template_id(isolated_custom_dirs):
    from cartography_engine.custom_products import (
        clone_from_official,
        dispatch_template_id_for_custom,
        load_custom_template_for_generate,
    )

    clone_from_official("croquis_municipal", custom_id="custom_dispatch_x")
    tpl = load_custom_template_for_generate("custom_dispatch_x")
    assert dispatch_template_id_for_custom(tpl) == "croquis_municipal"


def test_health_capability_p6():
    from cartography_engine import __version__
    from cartography_engine.services import health_payload

    # health puede fallar sin DB; capabilities se arman antes — si falla, skip soft
    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    assert h.get("registry_phase") == "P9"
    assert "custom_product_builder" in (h.get("capabilities") or [])
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 60)
