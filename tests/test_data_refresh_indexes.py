"""Data Refresh: índices recreados sobre la tabla nueva tras el swap."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


class FakeCursor:
    """Simula pg_indexes en memoria: {indexname: (tablename, indexdef)}."""

    def __init__(self, indexes):
        self.indexes = dict(indexes)
        self.executed = []
        self._result = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        self.executed.append(text)
        self._result = []
        if text.startswith("SELECT indexname, indexdef FROM pg_indexes"):
            _schema, table = params
            self._result = [
                {"indexname": n, "indexdef": d}
                for n, (t, d) in sorted(self.indexes.items())
                if t == table
            ]
        elif text.startswith("SELECT 1 FROM pg_indexes"):
            _schema, name = params
            self._result = [{"?column?": 1}] if name in self.indexes else []
        elif text.startswith("ALTER INDEX"):
            parts = text.split('"')
            old, new = parts[3], parts[5]
            self.indexes[new] = self.indexes.pop(old)
        elif text.startswith("CREATE"):
            name = text.split('"')[1]
            table = text.split('"')[5]
            self.indexes[name] = (table, text.replace(f'"geo"."{table}"', f"geo.{table}"))

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result[0] if self._result else None


def test_index_signature_ignores_name_and_table():
    from data_refresh.service import _index_signature

    a = _index_signature("CREATE INDEX idx_a ON geo.c_denue__dr_bak_x USING btree (cve_mun)")
    b = _index_signature('CREATE INDEX IF NOT EXISTS "otro" ON "geo"."c_denue" USING btree (cve_mun)')
    assert a == b == ("btree", "using btree (cve_mun)")


def test_clone_recreates_on_dest_with_stable_names():
    from data_refresh.service import _clone_useful_indexes

    bak = "c_denue__dr_bak_abc"
    cur = FakeCursor(
        {
            "c_denue_pkey": (bak, f"CREATE UNIQUE INDEX c_denue_pkey ON geo.{bak} USING btree (gid)"),
            "idx_c_denue_cve_mun": (bak, f"CREATE INDEX idx_c_denue_cve_mun ON geo.{bak} USING btree (cve_mun)"),
            "idx_c_denue_nom_trgm": (
                bak,
                f"CREATE INDEX idx_c_denue_nom_trgm ON geo.{bak} USING gin (nom_estab gin_trgm_ops)",
            ),
            "idx_c_denue_the_geom": (bak, f"CREATE INDEX idx_c_denue_the_geom ON geo.{bak} USING gist (the_geom)"),
            "dr_x_the_geom_geom_idx": ("c_denue", "CREATE INDEX dr_x_the_geom_geom_idx ON geo.c_denue USING gist (the_geom)"),
        }
    )

    out = _clone_useful_indexes(cur, "geo", bak, "c_denue", tag="abc12345")

    assert sorted(out["created"]) == ["idx_c_denue_cve_mun", "idx_c_denue_nom_trgm"]
    assert out["skipped"] == ["idx_c_denue_the_geom"]
    assert out["errors"] == []
    assert cur.indexes["idx_c_denue_cve_mun"][0] == "c_denue"
    assert cur.indexes["idx_c_denue_nom_trgm"][0] == "c_denue"
    assert cur.indexes["idx_c_denue_cve_mun_vabc12345"][0] == bak
    assert "c_denue_pkey" in cur.indexes and cur.indexes["c_denue_pkey"][0] == bak


def test_clone_normalizes_duplicate_prefix_from_old_bug():
    from data_refresh.service import _clone_useful_indexes

    ver = "c_denue__dr_ver_20260928_0b547a00"
    cur = FakeCursor(
        {
            "c_denue_idx_c_denue_cve_loc": (
                ver,
                f"CREATE INDEX c_denue_idx_c_denue_cve_loc ON geo.{ver} USING btree (cve_loc)",
            ),
            "idx_c_denue_cve_loc": (ver, f"CREATE INDEX idx_c_denue_cve_loc ON geo.{ver} USING btree (cve_loc)"),
        }
    )

    out = _clone_useful_indexes(cur, "geo", ver, "c_denue", tag="fix")

    assert out["created"] == ["idx_c_denue_cve_loc"]
    assert out["skipped"] == ["idx_c_denue_cve_loc"]
    assert cur.indexes["idx_c_denue_cve_loc"][0] == "c_denue"
