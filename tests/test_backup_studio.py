from pathlib import Path

from data_refresh import backup_studio as bs


def test_dump_file_name_matches_installer_convention():
    assert bs.dump_file_name("AMIGO-00-CORE") == "amigo_00_core.backup"
    assert bs.dump_file_name("AMIGO-12-GRO") == "amigo_12_gro.backup"
    assert bs.dump_file_name("GroSIG_Cartography") == "grosig_cartography.backup"


def test_parse_db_url_decodes_percent_encoded_credentials():
    db = bs._parse_db_url("postgresql://grosig:p%40ss%3Aw%2Frd@db_mapas:5433/AMIGO-00-CORE")
    assert db["password"] == "p@ss:w/rd"
    assert db["user"] == "grosig"
    assert db["port"] == "5433"
    assert db["dbname"] == "AMIGO-00-CORE"


def test_legacy_options_map_to_components():
    old = {"include_atlas": True, "include_cartography": False, "include_config": True}
    assert bs._normalize_components(old) == ["impl", "config"]
    assert bs._normalize_components({"components": ["core", "bogus", "mbtiles"]}) == ["core", "mbtiles"]


def test_sanitize_yaml_strips_passwords(tmp_path: Path):
    src = tmp_path / "martin.yaml"
    src.write_text(
        "postgres:\n  connection_string: postgresql://martin:s3cr3t@db:5432/x\n  password: otra\n",
        encoding="utf-8",
    )
    dest = tmp_path / "out" / "martin.yaml"
    bs._sanitize_yaml(src, dest)
    text = dest.read_text(encoding="utf-8")
    assert "s3cr3t" not in text and "otra" not in text
    assert "postgresql://martin:***@db:5432/x" in text
