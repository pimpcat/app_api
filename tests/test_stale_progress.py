"""Progreso huérfano: no marcar una entrega viva en otro worker (multi-worker)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _iso(minutes_ago: int) -> str:
    ts = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_job_alive_uses_status_and_heartbeat(monkeypatch):
    from inegi_watcher import deliver

    monkeypatch.setattr(
        deliver, "get_job", lambda jid: {"status": "importing", "updated_at": _iso(2)}
    )
    assert deliver._job_alive("x") is True
    # Fila en curso pero sin latido (proceso muerto): se considera muerta.
    monkeypatch.setattr(
        deliver, "get_job", lambda jid: {"status": "importing", "updated_at": _iso(90)}
    )
    assert deliver._job_alive("x") is False
    # Estado final: no está vivo.
    monkeypatch.setattr(
        deliver, "get_job", lambda jid: {"status": "applied", "updated_at": _iso(1)}
    )
    assert deliver._job_alive("x") is False
    monkeypatch.setattr(deliver, "get_job", lambda jid: None)
    assert deliver._job_alive("x") is False
    # Sin job_id no hay nada que verificar.
    assert deliver._job_alive("") is None


def test_stale_deliver_kept_when_job_alive(monkeypatch):
    from inegi_watcher import deliver

    monkeypatch.setattr(deliver, "_deliver_busy", lambda: False)
    monkeypatch.setattr("inegi_watcher.pipeline.pipeline_busy_any_worker", lambda: False)
    monkeypatch.setattr(
        deliver, "get_job", lambda jid: {"status": "importing", "updated_at": _iso(2)}
    )
    wrote = []
    monkeypatch.setattr(deliver, "write_deliver_progress", lambda p: wrote.append(p))
    prog = {
        "status": "comparing",
        "job_id": "bf594a7b8516e2fa07466f57",
        "updated_at": "2020-01-01T00:00:00Z",
    }
    out = deliver._mark_stale_deliver(dict(prog))
    assert out["status"] == "comparing"
    assert wrote == []


def test_stale_deliver_marked_when_job_dead(monkeypatch):
    from inegi_watcher import deliver

    monkeypatch.setattr(deliver, "_deliver_busy", lambda: False)
    monkeypatch.setattr("inegi_watcher.pipeline.pipeline_busy_any_worker", lambda: False)
    monkeypatch.setattr(
        deliver, "get_job", lambda jid: {"status": "failed", "updated_at": _iso(90)}
    )
    wrote = []
    monkeypatch.setattr(deliver, "write_deliver_progress", lambda p: wrote.append(p))
    prog = {
        "status": "comparing",
        "job_id": "bf594a7b8516e2fa07466f57",
        "updated_at": "2020-01-01T00:00:00Z",
    }
    out = deliver._mark_stale_deliver(dict(prog))
    assert out["status"] == "error"
    assert out["error"] == "STALE_DELIVER_PROGRESS"
    assert len(wrote) == 1
