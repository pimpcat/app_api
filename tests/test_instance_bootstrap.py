"""Bootstrap de instancia: tablas base declaradas (revisión 3.10)."""

from __future__ import annotations

from pathlib import Path


def test_bootstrap_sql_declares_base_tables():
    sql = (Path(__file__).resolve().parents[1] / "amigo" / "nodo_nn_bootstrap.sql").read_text(
        encoding="utf-8"
    )
    for table in (
        "atlas_admin.watcher_profile",
        "atlas_admin.layer_publications",
        "atlas_admin.data_refresh_jobs",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "idx_data_refresh_jobs_created" in sql
