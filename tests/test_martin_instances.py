"""Fase B: instancias federadas en YAML Martin (sin if cve_ent)."""

from __future__ import annotations


def test_martin_source_prefix_from_connection_key():
    from amigo.martin.instances import martin_source_prefix

    assert martin_source_prefix("amigo_17_mor") == "amigo_17_mor"
    assert martin_source_prefix("AMIGO-17-MOR") == "amigo_17_mor"


def test_impl_database_name_from_dsn(monkeypatch):
    monkeypatch.setenv(
        "AMIGO_IMPL_MARTIN_DATABASE_URL",
        "postgresql://grosig_martin:x@db_mapas:5432/AMIGO-12-GRO",
    )
    from amigo.martin.instances import impl_database_name

    assert impl_database_name() == "AMIGO-12-GRO"


def test_connection_string_swaps_database(monkeypatch):
    monkeypatch.setenv(
        "AMIGO_IMPL_MARTIN_DATABASE_URL",
        "postgresql://grosig_martin:secret@db_mapas:5432/AMIGO-12-GRO",
    )
    from amigo.martin.instances import martin_connection_string_for_database

    url = martin_connection_string_for_database("AMIGO-17-MOR")
    assert url.endswith("/AMIGO-17-MOR")
    assert "grosig_martin" in url
    assert "AMIGO-12-GRO" not in url


def test_list_federated_skips_impl_and_inactive(monkeypatch):
    monkeypatch.setenv(
        "AMIGO_IMPL_MARTIN_DATABASE_URL",
        "postgresql://u:p@h:5432/AMIGO-12-GRO",
    )
    monkeypatch.setattr(
        "amigo.nodo_provision.list_instancias",
        lambda: [
            {
                "cve_ent": "12",
                "connection_key": "amigo_12_gro",
                "database_name": "AMIGO-12-GRO",
                "estado": "ACTIVA",
            },
            {
                "cve_ent": "17",
                "connection_key": "amigo_17_mor",
                "database_name": "AMIGO-17-MOR",
                "estado": "PILOTO",
            },
            {
                "cve_ent": "21",
                "connection_key": "amigo_21_pue",
                "database_name": "AMIGO-21-PUE",
                "estado": "INACTIVA",
            },
        ],
    )
    from amigo.martin.instances import list_federated_martin_targets, martin_source_prefix_by_ent

    targets = list_federated_martin_targets()
    assert [t["database_name"] for t in targets] == ["AMIGO-17-MOR"]
    assert targets[0]["source_prefix"] == "amigo_17_mor"
    assert martin_source_prefix_by_ent() == {"17": "amigo_17_mor"}


def test_write_quotes_source_id_format_and_dsn(tmp_path):
    from amigo.martin.writer import write_martin_yaml

    path = write_martin_yaml(
        tmp_path / "martin-thematic.yaml",
        {
            "postgres": [
                {
                    "connection_string": "postgresql://grosig_martin:x@db_mapas:5432/AMIGO-17-MOR",
                    "auto_publish": {
                        "tables": {"source_id_format": "amigo_17_mor_{table}"}
                    },
                }
            ]
        },
    )
    text = path.read_text(encoding="utf-8")
    assert '"amigo_17_mor_{table}"' in text
    assert '"postgresql://grosig_martin:x@db_mapas:5432/AMIGO-17-MOR"' in text


def test_yaml_connection_resolves_env(monkeypatch):
    monkeypatch.setenv(
        "AMIGO_IMPL_MARTIN_DATABASE_URL",
        "postgresql://grosig_martin:x@db_mapas:5432/AMIGO-12-GRO",
    )
    monkeypatch.setenv(
        "AMIGO_CORE_MARTIN_DATABASE_URL",
        "postgresql://grosig_martin:x@db_mapas:5432/AMIGO-00-CORE",
    )
    from amigo.martin.instances import martin_yaml_connection

    assert martin_yaml_connection("impl").endswith("/AMIGO-12-GRO")
    assert martin_yaml_connection("core").endswith("/AMIGO-00-CORE")


def test_write_leaves_env_placeholders_unquoted(tmp_path):
    from amigo.martin.writer import write_martin_yaml

    path = write_martin_yaml(
        tmp_path / "martin-thematic.yaml",
        {
            "postgres": [
                {"connection_string": "${AMIGO_IMPL_MARTIN_DATABASE_URL}"},
                {"connection_string": "${AMIGO_CORE_MARTIN_DATABASE_URL}"},
            ]
        },
    )
    text = path.read_text(encoding="utf-8")
    assert 'connection_string: ${AMIGO_IMPL_MARTIN_DATABASE_URL}' in text
    assert 'connection_string: ${AMIGO_CORE_MARTIN_DATABASE_URL}' in text
    assert '"${AMIGO_IMPL_MARTIN_DATABASE_URL}"' not in text


def test_restart_skipped_when_auto_restart_disabled(monkeypatch):
    monkeypatch.setenv("MARTIN_AUTO_RESTART", "false")
    from amigo.martin.control import restart_martin_service

    out = restart_martin_service("martin_thematic")
    assert out["ok"] is False
    assert out["skipped"] is True
    assert "MARTIN_AUTO_RESTART" in out["reason"]
