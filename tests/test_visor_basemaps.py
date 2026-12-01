"""Mapas base administrables (Visor Studio → Mapas base).

``docker compose exec api_backend python -m pytest tests/test_visor_basemaps.py -q``
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

import visor_basemaps as svc  # noqa: E402


def _system():
    return [{"id": sid, "enabled": True} for sid in svc.SYSTEM_IDS]


def _catalog(*custom, default="osm"):
    return {"version": 1, "default": default, "basemaps": _system() + list(custom)}


def _xyz(**extra):
    return {"id": "carto", "label": "Carto claro", "type": "xyz",
            "url": "https://{s}.basemaps.example.com/{z}/{x}/{y}.png", "subdomains": "abc", **extra}


@pytest.fixture(autouse=True)
def no_platform(tmp_path, monkeypatch):
    path = tmp_path / "basemaps_platform.json"
    monkeypatch.setattr(svc, "platform_path", lambda: path)
    return path


@pytest.fixture()
def tmp_file(tmp_path, monkeypatch):
    path = tmp_path / "basemaps.json"
    monkeypatch.setattr(svc, "basemaps_path", lambda: path)
    audits = []
    monkeypatch.setattr(svc, "_audit", lambda *a, **k: audits.append(a))
    return path, audits


# --- catálogo y validación ---


def test_missing_file_gives_system_defaults(tmp_file):
    out = svc.public_catalog()
    assert out["default"] == "osm"
    assert [b["id"] for b in out["basemaps"]] == list(svc.SYSTEM_IDS)
    local = next(b for b in out["basemaps"] if b["id"] == "local")
    assert local["requires_internet"] is False and "source" not in local


def test_system_basemaps_cannot_be_removed():
    cat = _catalog()
    cat["basemaps"] = [b for b in cat["basemaps"] if b["id"] != "inegi"]
    with pytest.raises(ValueError, match="no se pueden borrar"):
        svc.normalize_catalog(cat)


def test_system_entries_keep_only_safe_fields():
    cat = _catalog()
    cat["basemaps"][0] = {"id": "osm", "label": "Calles", "url": "https://x/{z}/{x}/{y}", "type": "wms"}
    out = svc.normalize_catalog(cat)["basemaps"][0]
    assert out == {"id": "osm", "system": True, "label": "Calles", "short": "OSM", "enabled": True}


@pytest.mark.parametrize(
    "bad, msg",
    [
        ({"url": "ftp://x/{z}/{x}/{y}"}, "debe empezar"),
        ({"url": "https://x/{z}/{x}.png"}, r"\{z\}, \{x\} y \{y\}"),
        ({"subdomains": ""}, "subdominios"),
        ({"attribution": "<script>"}, "no admite"),
        ({"id": "osm"}, "reservado"),
        ({"id": "1abc"}, "Identificador"),
        ({"minzoom": 10, "maxzoom": 5}, "mínimo"),
        ({"bounds": [10, 0, 5, 1]}, "Límites"),
        ({"type": "tilejson", "url": "https://x/t.json", "proxy": True}, "proxy"),
        ({"type": "wms", "url": "https://x/wms"}, "LAYERS"),
    ],
)
def test_custom_validation_errors(bad, msg):
    with pytest.raises(ValueError, match=msg):
        svc.normalize_custom(_xyz(**bad))


def test_default_must_be_visible_and_ids_unique():
    with pytest.raises(ValueError, match="predeterminado"):
        svc.normalize_catalog(_catalog(_xyz(enabled=False), default="carto"))
    with pytest.raises(ValueError, match="repetido"):
        svc.normalize_catalog(_catalog(_xyz(), _xyz()))


# --- fuente MapLibre ---


def test_xyz_source_expands_subdomains_and_tms():
    src = svc.build_source(svc.normalize_custom(_xyz(scheme="tms", attribution="© Carto")))
    assert src["tiles"] == [f"https://{s}.basemaps.example.com/{{z}}/{{x}}/{{y}}.png" for s in "abc"]
    assert src["scheme"] == "tms" and src["attribution"] == "© Carto"


def test_wms_source_uses_bbox_placeholder_and_crs():
    e = svc.normalize_custom({"id": "geo", "label": "Geo", "type": "wms",
                              "url": "https://srv/wms?map=a", "layers": "base capa", "version": "1.3.0"})
    tile = svc.build_source(e)["tiles"][0]
    assert tile.startswith("https://srv/wms?map=a&SERVICE=WMS&REQUEST=GetMap")
    assert "CRS=EPSG:3857" in tile and "BBOX={bbox-epsg-3857}" in tile and "LAYERS=base%20capa" in tile
    e["version"] = "1.1.1"
    assert "SRS=EPSG:3857" in svc.tile_templates(e)[0]


def test_wmts_kvp_and_rest_templates():
    kvp = svc.normalize_custom({"id": "inegi2", "label": "I", "type": "wmts", "url": "https://srv/wmts",
                                "layer": "MapaBase", "tilematrixset": "EPSG:900913",
                                "tilematrix_prefix": "EPSG:900913:"})
    t = svc.tile_templates(kvp)[0]
    assert "TILEMATRIX=EPSG:900913:{z}" in t and "TILEROW={y}" in t and "TILECOL={x}" in t
    rest = svc.normalize_custom({"id": "rest_wmts", "label": "R", "type": "wmts",
                                 "url": "https://srv/{Style}/{TileMatrixSet}/{TileMatrix}/{TileRow}/{TileCol}.png",
                                 "tilematrixset": "GoogleMapsCompatible"})
    assert svc.tile_templates(rest)[0] == "https://srv/default/GoogleMapsCompatible/{z}/{y}/{x}.png"


def test_proxy_and_tilejson_sources():
    p = svc.build_source(svc.normalize_custom(_xyz(proxy=True)))
    assert p["tiles"] == ["/api/visor/basemaps/carto/tile/{z}/{x}/{y}"]
    tj = svc.build_source(svc.normalize_custom({"id": "tj", "label": "TJ", "type": "tilejson",
                                                "url": "https://srv/t.json"}))
    assert tj == {"type": "raster", "tileSize": 256, "url": "https://srv/t.json"}


def test_upstream_url_bbox_and_tms_flip():
    wms = svc.normalize_custom({"id": "wms_test", "label": "W", "type": "wms", "url": "https://s/wms", "layers": "a"})
    url = svc.upstream_tile_url(wms, 0, 0, 0)
    half = svc.WEBMERCATOR_HALF
    assert f"BBOX={-half},{-half},{half},{half}" in url
    tms = svc.normalize_custom(_xyz(scheme="tms", url="https://t/{z}/{x}/{y}.png", subdomains=""))
    assert svc.upstream_tile_url(tms, 2, 1, 0) == "https://t/2/1/3.png"


def test_proxy_tile_rejects_non_proxy(tmp_file):
    path, _ = tmp_file
    path.write_text(json.dumps(_catalog(_xyz())), encoding="utf-8")
    with pytest.raises(LookupError):
        svc.fetch_proxy_tile("carto", 1, 0, 0)
    with pytest.raises(LookupError):
        svc.fetch_proxy_tile("osm", 1, 0, 0)


# --- capacidades ---


def test_parse_wms_inherits_crs():
    xml = """<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms"><Capability>
      <Request><GetMap><Format>image/png</Format><Format>image/jpeg</Format></GetMap></Request>
      <Layer><Title>Raíz</Title><CRS>EPSG:3857</CRS>
        <Layer><Name>calles</Name><Title>Calles</Title><Style><Name>gris</Name></Style></Layer>
        <Layer><Name>otra</Name><Title>Otra</Title></Layer>
      </Layer></Capability></WMS_Capabilities>"""
    out = svc._parse_wms(ET.fromstring(xml))
    assert out["version"] == "1.3.0" and out["formats"] == ["image/png", "image/jpeg"]
    assert [l["name"] for l in out["layers"]] == ["calles", "otra"]
    assert all(l["webmercator"] for l in out["layers"])
    assert out["layers"][0]["styles"] == ["gris"]


def test_parse_wmts_detects_prefix_and_webmercator():
    xml = """<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1">
      <Contents>
        <Layer><ows:Title>Mapa</ows:Title><ows:Identifier>mapa</ows:Identifier>
          <Style isDefault="true"><ows:Identifier>normal</ows:Identifier></Style>
          <Format>image/png</Format>
          <TileMatrixSetLink><TileMatrixSet>EPSG:900913</TileMatrixSet></TileMatrixSetLink>
          <ResourceURL resourceType="tile" format="image/png" template="https://s/{TileMatrix}/{TileRow}/{TileCol}.png"/>
        </Layer>
        <TileMatrixSet><ows:Identifier>EPSG:900913</ows:Identifier>
          <ows:SupportedCRS>urn:ogc:def:crs:EPSG::900913</ows:SupportedCRS>
          <TileMatrix><ows:Identifier>EPSG:900913:0</ows:Identifier></TileMatrix>
          <TileMatrix><ows:Identifier>EPSG:900913:1</ows:Identifier></TileMatrix>
        </TileMatrixSet>
      </Contents></Capabilities>"""
    lyr = svc._parse_wmts(ET.fromstring(xml))["layers"][0]
    assert lyr["identifier"] == "mapa" and lyr["default_style"] == "normal"
    assert lyr["tilematrixsets"] == [{"id": "EPSG:900913", "webmercator": True, "prefix": "EPSG:900913:"}]
    assert lyr["resource_url"].endswith("{TileCol}.png")


# --- guardar / deshacer ---


def test_save_and_restore_previous(tmp_file):
    path, audits = tmp_file
    svc.save_catalog(_catalog(), user_id=1)
    res = svc.save_catalog(_catalog(_xyz(), default="carto"), user_id=1)
    assert "agregó Carto claro" in res["summary"] and "predeterminado" in res["summary"]
    assert json.loads(path.read_text(encoding="utf-8"))["default"] == "carto"
    assert svc.public_catalog()["basemaps"][-1]["source"]["tiles"][0].startswith("https://a.")
    svc.restore_previous(user_id=1)
    assert json.loads(path.read_text(encoding="utf-8"))["default"] == "osm"
    assert len(audits) == 3


# --- modo internet y fuentes de sistema ---


def test_internet_mode_saved_and_public(tmp_file):
    assert svc.public_catalog()["internet"] == "auto"
    cat = _catalog()
    cat["internet"] = "offline"
    res = svc.save_catalog(cat, user_id=1)
    assert "sin internet" in res["summary"]
    assert svc.public_catalog()["internet"] == "offline"
    cat["internet"] = "quizas"
    with pytest.raises(ValueError, match="internet"):
        svc.normalize_catalog(cat)


def test_admin_state_exposes_system_sources(tmp_file):
    src = svc.admin_state()["system_sources"]
    assert set(src) == set(svc.SYSTEM_IDS)
    assert src["inegi"]["proxy"] is True and src["local"]["type"] == "mbtiles"


# --- mapas base de plataforma ---


def _platform(path, *entries):
    path.write_text(json.dumps({"version": 1, "basemaps": list(entries)}), encoding="utf-8")


def test_platform_entries_appear_and_keep_source_from_file(tmp_file, no_platform):
    _platform(no_platform, _xyz(id="nacional", label="Nacional", proxy=True), {"id": "roto", "type": "xyz"})
    cat = svc.normalize_catalog(_catalog())
    nac = cat["basemaps"][-1]
    assert nac == {"id": "nacional", "platform": True, "label": "Nacional", "short": "Nacional", "enabled": True}
    assert "roto" not in [b["id"] for b in cat["basemaps"]]
    pub = svc.public_catalog()["basemaps"][-1]
    assert pub["platform"] is True and pub["source"]["tiles"] == ["/api/visor/basemaps/nacional/tile/{z}/{x}/{y}"]


def test_platform_source_cannot_be_overridden_by_studio(tmp_file, no_platform):
    _platform(no_platform, _xyz(id="nacional", label="Nacional"))
    cat = _catalog({"id": "nacional", "label": "Mío", "type": "xyz", "url": "https://malo/{z}/{x}/{y}.png"})
    out = svc.normalize_catalog(cat)["basemaps"][-1]
    assert out == {"id": "nacional", "platform": True, "label": "Mío", "short": "Nacional", "enabled": True}
    assert svc.resolve_entry(out)["url"] == "https://{s}.basemaps.example.com/{z}/{x}/{y}.png"


def test_platform_entry_removed_from_file_is_dropped(tmp_file, no_platform):
    cat = _catalog({"id": "viejo", "platform": True, "label": "Viejo", "short": "V", "enabled": True},
                   default="viejo")
    out = svc.normalize_catalog(cat)
    assert [b["id"] for b in out["basemaps"]] == list(svc.SYSTEM_IDS)
    assert out["default"] == "osm"


# --- probar fuente (red simulada) ---

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _fake_probe(ok_until=19, acao="*", tms=False):
    def probe(url, origin, *, limit=0):
        parts = url.rstrip(".png").split("/")
        z, x, y = int(parts[-3]), int(parts[-2]), int(parts[-1])
        expect_y = svc._lonlat_to_tile(*svc.PROBE_POINT, z)[1]
        if tms:
            expect_y = (2**z) - 1 - expect_y
        good = z <= ok_until and y == expect_y
        return {"url": url, "status": 200 if good else 404, "mime": "image/png" if good else None,
                "size": 70, "acao": acao, "error": None if good else "HTTP 404"}
    return probe


def _status(res, cid):
    return next(c["status"] for c in res["checks"] if c["id"] == cid)


def test_check_detects_maxzoom_and_cors(monkeypatch):
    monkeypatch.setattr(svc, "_probe", _fake_probe(ok_until=12, acao=None))
    res = svc.check_source(_xyz(url="https://t/{z}/{x}/{y}.png", subdomains=""), origin="https://portal")
    assert _status(res, "tiles") == "ok" and _status(res, "https") == "ok"
    assert _status(res, "zoom") == "warn" and res["suggest"]["maxzoom"] == 12
    assert _status(res, "cors") == "fail" and res["suggest"]["proxy"] is True
    assert res["ok"] is False


def test_check_detects_tms_scheme(monkeypatch):
    monkeypatch.setattr(svc, "_probe", _fake_probe(acao="*", tms=True))
    res = svc.check_source(_xyz(url="http://t/{z}/{x}/{y}.png", subdomains=""), origin="https://portal")
    assert _status(res, "https") == "warn"
    assert res["suggest"].get("scheme") == "tms"


def test_check_all_good_with_proxy(monkeypatch):
    monkeypatch.setattr(svc, "_probe", _fake_probe(acao=None))
    res = svc.check_source(_xyz(url="https://t/{z}/{x}/{y}.png", subdomains="", proxy=True))
    assert res["ok"] is True and _status(res, "cors") == "info" and _status(res, "esquema") == "ok"


def test_check_origin_blocked_suggests_proxy(monkeypatch):
    base = _fake_probe(acao=None)

    def probe(url, origin, *, limit=0):
        r = base(url, origin)
        if origin:
            return {**r, "status": 403, "mime": None, "error": "HTTP 403"}
        return r

    monkeypatch.setattr(svc, "_probe", probe)
    res = svc.check_source(_xyz(url="https://t/{z}/{x}/{y}.png", subdomains=""), origin="https://portal")
    assert _status(res, "tiles") == "ok" and _status(res, "cors") == "fail"
    assert res["suggest"]["proxy"] is True
    with_proxy = svc.check_source(_xyz(url="https://t/{z}/{x}/{y}.png", subdomains="", proxy=True),
                                  origin="https://portal")
    assert with_proxy["ok"] is True


def test_check_invalid_data_and_no_tiles(monkeypatch):
    assert svc.check_source({"type": "xyz"})["ok"] is False
    monkeypatch.setattr(svc, "_probe", _fake_probe(ok_until=-1))
    res = svc.check_source(_xyz(url="https://t/{z}/{x}/{y}.png", subdomains=""))
    assert _status(res, "tiles") == "fail" and res["ok"] is False
