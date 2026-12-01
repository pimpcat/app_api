"""Health opcional de la bandeja Supabase (paquetes), controlado por .env."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

from amigo_inbox.client import (
    config_status,
    fetch_packages,
    inbox_bucket,
    inbox_health_enabled,
    supabase_remote_active,
)


def inbox_health_payload() -> Dict[str, Any]:
    """
    Diagnóstico de la bandeja (no toca PostGIS AMIGO).

    - enabled=false → {enabled: false, skipped: true}
    - enabled sin URL/clave → ok=false con motivo de configuración
    - enabled OK → cuenta/estado de paquetes vía REST PostgREST
    """
    cfg = config_status()
    out: Dict[str, Any] = {
        "enabled": cfg["enabled"],
        "bucket": cfg["bucket"],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    if not cfg["enabled"] or not supabase_remote_active():
        out["skipped"] = True
        out["ok"] = True
        out["supabase_active"] = bool(cfg.get("supabase_active"))
        out["hint"] = (
            "Bandeja en reposo (modo local / health off). "
            "Marco: Vigilancia INEGI. Para sondear Supabase: "
            "AMIGO_INBOX_SUPABASE_ACTIVE=true y AMIGO_INBOX_HEALTH_ENABLED=true."
        )
        return out

    if not cfg["configured"]:
        out["ok"] = False
        out["error"] = "missing_config"
        out["hint"] = (
            "Falta AMIGO_INBOX_SUPABASE_URL y/o "
            "AMIGO_INBOX_SUPABASE_SERVICE_KEY (o ANON_KEY)."
        )
        return out

    out["supabase_host"] = cfg["supabase_host"]
    rows, err = fetch_packages(limit=20)
    if err:
        out.update(err)
        return out
    assert rows is not None

    by_status: Dict[str, int] = {}
    for row in rows:
        st = str((row or {}).get("status") or "unknown")
        by_status[st] = by_status.get(st, 0) + 1

    recent = []
    for row in rows[:5]:
        recent.append(
            {
                "package_id": row.get("package_id"),
                "status": row.get("status"),
                "storage_prefix": row.get("storage_prefix"),
                "amigo_keys": row.get("amigo_keys"),
                "uploaded_at": row.get("uploaded_at"),
            }
        )

    out["ok"] = True
    out["packages_sampled"] = len(rows)
    out["by_status"] = by_status
    out["recent"] = recent
    pending = (
        by_status.get("received", 0)
        + by_status.get("validated", 0)
        + by_status.get("pending_apply", 0)
    )
    out["pending_apply_signal"] = pending
    # bucket documentado (storage no se lista aquí)
    out["bucket"] = inbox_bucket()
    return out
