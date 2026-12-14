"""Semáforo de siembra del alta (revisión 3.8): estado persistido y strict_seed."""

from __future__ import annotations


class _Cur:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append((" ".join(str(sql).split()), params))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Conn:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return _Cur(self.log)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Mgr:
    def __init__(self, log):
        self.log = log

    def core_connection(self):
        return _Conn(self.log)


def test_seed_status_persisted_on_instance(monkeypatch):
    from amigo import nodo_provision as np

    log = []
    monkeypatch.setattr(np, "get_connection_manager", lambda: _Mgr(log))
    monkeypatch.setattr(np, "_SEED_COLUMNS_READY", False)

    np.save_seed_status("12", watchers={"ok": True, "count": 31}, kit_base={"ok": True})

    sqls = [s for s, _ in log]
    assert any("ALTER TABLE sistema.instancia" in s for s in sqls)
    updates = [(s, p) for s, p in log if s.startswith("UPDATE sistema.instancia")]
    assert len(updates) == 1
    sql, params = updates[0]
    assert "watchers_seeded_at = NOW()" in sql
    assert "watchers_seed_error = NULL" in sql
    assert "kit_base_seeded_at = NOW()" in sql
    assert params == [31, "12"]

    # Segunda llamada: el ALTER no se repite; un fallo deja el error persistido.
    log.clear()
    np.save_seed_status("12", watchers={"ok": False, "error": "sin BD"})
    assert not any("ALTER TABLE" in s for s, _ in log)
    assert log[-1][1] == ["sin BD", "12"]


def test_seed_watchers_safe_counts_seeded_and_kept(monkeypatch):
    from amigo import nodo_provision as np
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr(
        ps,
        "seed_instance",
        lambda ck, ent, nombre: {
            "ok": True,
            "seeded": ["denue"],
            "kept": ["clues", "rnc"],
            "slug": "morelos",
            "connection_key": ck,
            "cve_ent": ent,
        },
    )
    monkeypatch.setattr(np.CoreRepository, "get_entity", lambda self, ent: {"nomgeo": "Morelos"})
    res = np._seed_watchers_safe(
        {"cve_ent": "17", "connection_key": "amigo_17_mor", "nombre": "Morelos"}
    )
    assert res == {"ok": True, "seeded": 1, "kept": 2, "count": 3, "slug": "morelos"}


def test_seed_watchers_safe_reports_error(monkeypatch):
    from amigo import nodo_provision as np
    from inegi_watcher import profile_store as ps

    def _boom(*a, **k):
        raise RuntimeError("BD caída")

    monkeypatch.setattr(ps, "seed_instance", _boom)
    monkeypatch.setattr(np.CoreRepository, "get_entity", lambda self, ent: {})
    res = np._seed_watchers_safe({"cve_ent": "17", "connection_key": "amigo_17_mor"})
    assert res == {"ok": False, "error": "BD caída"}


def test_strict_seed_failures():
    from amigo.nodo_provision import _strict_seed_failures

    assert _strict_seed_failures({"watchers": {"ok": True}, "kit_base": {"ok": True}}) == []
    assert _strict_seed_failures(
        {"watchers": {"ok": False, "error": "x"}, "kit_base": {"ok": True}}
    ) == ["watchers"]
    # Sin siembra pedida (claves ausentes) no hay fallo.
    assert _strict_seed_failures({}) == []
