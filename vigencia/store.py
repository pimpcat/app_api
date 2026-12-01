"""Acceso a tablas SVTI en atlas_admin."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from auth.users import ADMIN_SCHEMA
from database import get_db
from vigencia.schema import ensure_schema


def _row(d: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not d:
        return None
    out = dict(d)
    for k, v in list(out.items()):
        if isinstance(v, (date, datetime)):
            out[k] = v.isoformat()
    return out


def list_sources(*, enabled_only: bool = True) -> List[Dict[str, Any]]:
    ensure_schema()
    where = "WHERE c.enabled = TRUE" if enabled_only else ""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT c.*, p.frequency_type, p.policy_mode,
                       p.expected_release_month, p.expected_release_day,
                       p.grace_period_days, p.upcoming_window_days,
                       p.review_interval_days,
                       s.active_edition_id, s.status, s.status_reason,
                       s.next_review_at, s.last_reviewed_at, s.last_reviewed_by,
                       s.alert_key, s.computed_at AS state_computed_at
                  FROM {ADMIN_SCHEMA}.source_catalog c
                  LEFT JOIN {ADMIN_SCHEMA}.source_temporal_policy p
                    ON p.source_key = c.source_key
                  LEFT JOIN {ADMIN_SCHEMA}.source_instance_state s
                    ON s.source_key = c.source_key
                  {where}
                 ORDER BY c.source_name
                """
            )
            return [_row(r) or {} for r in (cur.fetchall() or [])]


def fetch_summary_snapshot() -> Tuple[List[Dict[str, Any]], Set[str]]:
    """
    Una sola lectura para el banner del portal: catálogo + política + estado +
    edición activa. Evita el N+1 de recompute_source por cada fuente.
    Devuelve (filas, source_keys_con_edición_pendiente_distinta_de_la_activa).
    """
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT c.source_key, c.source_name, c.publisher, c.source_url,
                       c.requires_temporality, c.enabled,
                       p.frequency_type, p.policy_mode,
                       p.expected_release_month, p.expected_release_day,
                       p.grace_period_days, p.upcoming_window_days,
                       p.review_interval_days,
                       s.active_edition_id, s.status, s.status_reason,
                       s.next_review_at, s.last_reviewed_at, s.alert_key,
                       e.id AS edition_id,
                       e.edition_label, e.reference_period_label,
                       e.publication_date, e.loaded_at, e.pending_incorporation
                  FROM {ADMIN_SCHEMA}.source_catalog c
                  LEFT JOIN {ADMIN_SCHEMA}.source_temporal_policy p
                    ON p.source_key = c.source_key
                  LEFT JOIN {ADMIN_SCHEMA}.source_instance_state s
                    ON s.source_key = c.source_key
                  LEFT JOIN {ADMIN_SCHEMA}.source_edition e
                    ON e.id = s.active_edition_id
                 WHERE c.enabled = TRUE
                 ORDER BY c.source_name
                """
            )
            rows = [_row(r) or {} for r in (cur.fetchall() or [])]
            cur.execute(
                f"""
                SELECT source_key, id
                  FROM {ADMIN_SCHEMA}.source_edition
                 WHERE pending_incorporation = TRUE
                """
            )
            pending_rows = cur.fetchall() or []
    active_by_key = {
        str(r.get("source_key")): int(r["active_edition_id"])
        for r in rows
        if r.get("source_key") and r.get("active_edition_id") is not None
    }
    pending_later: Set[str] = set()
    for pr in pending_rows:
        sk = str(pr.get("source_key") or "")
        eid = int(pr.get("id") or 0)
        if not sk or not eid:
            continue
        if active_by_key.get(sk) != eid:
            pending_later.add(sk)
    return rows, pending_later


def batch_upsert_states(updates: List[Dict[str, Any]]) -> None:
    """Persiste estados recalculados en un solo commit (banner / summary)."""
    if not updates:
        return
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            for u in updates:
                cur.execute(
                    f"""
                    INSERT INTO {ADMIN_SCHEMA}.source_instance_state (
                      source_key, active_edition_id, status, status_reason,
                      next_review_at, alert_key, computed_at, updated_at
                    ) VALUES (
                      %s, %s, %s, %s, %s, %s, NOW(), NOW()
                    )
                    ON CONFLICT (source_key) DO UPDATE SET
                      active_edition_id = COALESCE(
                        EXCLUDED.active_edition_id,
                        {ADMIN_SCHEMA}.source_instance_state.active_edition_id
                      ),
                      status = EXCLUDED.status,
                      status_reason = EXCLUDED.status_reason,
                      next_review_at = EXCLUDED.next_review_at,
                      alert_key = EXCLUDED.alert_key,
                      computed_at = NOW(),
                      updated_at = NOW()
                    """,
                    (
                        u["source_key"],
                        u.get("active_edition_id"),
                        u["status"],
                        u.get("status_reason"),
                        u.get("next_review_at"),
                        u.get("alert_key"),
                    ),
                )
        conn.commit()


def get_source(source_key: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    key = (source_key or "").strip()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT c.*, p.frequency_type, p.policy_mode,
                       p.expected_release_month, p.expected_release_day,
                       p.grace_period_days, p.upcoming_window_days,
                       p.review_interval_days,
                       s.active_edition_id, s.status, s.status_reason,
                       s.next_review_at, s.last_reviewed_at, s.last_reviewed_by,
                       s.alert_key, s.computed_at AS state_computed_at
                  FROM {ADMIN_SCHEMA}.source_catalog c
                  LEFT JOIN {ADMIN_SCHEMA}.source_temporal_policy p
                    ON p.source_key = c.source_key
                  LEFT JOIN {ADMIN_SCHEMA}.source_instance_state s
                    ON s.source_key = c.source_key
                 WHERE c.source_key = %s
                """,
                (key,),
            )
            row = cur.fetchone()
            if not row:
                return None
            src = _row(row) or {}
            cur.execute(
                f"""
                SELECT consumer_type, consumer_id
                  FROM {ADMIN_SCHEMA}.source_consumer
                 WHERE source_key = %s
                 ORDER BY consumer_type, consumer_id
                """,
                (key,),
            )
            src["consumers"] = [
                {"consumer_type": r["consumer_type"], "consumer_id": r["consumer_id"]}
                for r in (cur.fetchall() or [])
            ]
            if src.get("active_edition_id"):
                src["active_edition"] = get_edition(int(src["active_edition_id"]))
            else:
                src["active_edition"] = None
            return src


def get_policy(source_key: str) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM {ADMIN_SCHEMA}.source_temporal_policy
                 WHERE source_key = %s
                """,
                ((source_key or "").strip(),),
            )
            return _row(cur.fetchone())


def get_edition(edition_id: int) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM {ADMIN_SCHEMA}.source_edition WHERE id = %s
                """,
                (edition_id,),
            )
            return _row(cur.fetchone())


def get_active_edition(source_key: str) -> Optional[Dict[str, Any]]:
    src = get_source(source_key)
    if not src or not src.get("active_edition_id"):
        return None
    return get_edition(int(src["active_edition_id"]))


def list_pending_editions(source_key: str) -> List[Dict[str, Any]]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM {ADMIN_SCHEMA}.source_edition
                 WHERE source_key = %s AND pending_incorporation = TRUE
                 ORDER BY created_at DESC
                """,
                ((source_key or "").strip(),),
            )
            return [_row(r) or {} for r in (cur.fetchall() or [])]


def find_source_for_consumer(
    consumer_type: str, consumer_id: str
) -> Optional[Dict[str, Any]]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT c.source_key, c.requires_temporality, c.enabled,
                       c.source_name
                  FROM {ADMIN_SCHEMA}.source_consumer sc
                  JOIN {ADMIN_SCHEMA}.source_catalog c
                    ON c.source_key = sc.source_key
                 WHERE sc.consumer_type = %s AND sc.consumer_id = %s
                   AND c.enabled = TRUE
                 LIMIT 1
                """,
                ((consumer_type or "").strip(), (consumer_id or "").strip()),
            )
            return _row(cur.fetchone())


def map_source_keys_for_consumers(consumer_type: str) -> Dict[str, str]:
    """Mapa consumer_id → source_key para un tipo (p. ej. indicator)."""
    ensure_schema()
    ct = (consumer_type or "").strip()
    if not ct:
        return {}
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT sc.consumer_id, c.source_key
                  FROM {ADMIN_SCHEMA}.source_consumer sc
                  JOIN {ADMIN_SCHEMA}.source_catalog c
                    ON c.source_key = sc.source_key
                 WHERE sc.consumer_type = %s
                   AND c.enabled = TRUE
                """,
                (ct,),
            )
            out: Dict[str, str] = {}
            for r in cur.fetchall() or []:
                cid = str((r or {}).get("consumer_id") or "").strip()
                sk = str((r or {}).get("source_key") or "").strip()
                if cid and sk and cid not in out:
                    out[cid] = sk
            return out


def link_consumer(
    source_key: str, consumer_type: str, consumer_id: str
) -> bool:
    """Asocia consumidor a fuente. Idempotente. True si insertó o ya existía."""
    ensure_schema()
    sk = (source_key or "").strip()
    ct = (consumer_type or "").strip()
    cid = (consumer_id or "").strip()
    if not sk or not ct or not cid:
        return False
    if ct not in ("layer", "indicator", "table"):
        raise ValueError(f"CONSUMER_TYPE_INVALID:{ct}")
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM {ADMIN_SCHEMA}.source_catalog WHERE source_key = %s",
                (sk,),
            )
            if not cur.fetchone():
                raise ValueError(f"SOURCE_NOT_FOUND:{sk}")
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_consumer
                  (source_key, consumer_type, consumer_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (source_key, consumer_type, consumer_id) DO NOTHING
                """,
                (sk, ct, cid),
            )
            # Estado inicial si la fuente aún no tiene fila de instancia
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_instance_state
                  (source_key, status, status_reason, alert_key)
                VALUES (%s, 'TEMPORALITY_MISSING',
                        'La temporalidad de este insumo no está registrada',
                        %s)
                ON CONFLICT (source_key) DO NOTHING
                """,
                (sk, f"{sk}:missing"),
            )
        conn.commit()
    return True


def unlink_consumer(
    source_key: str, consumer_type: str, consumer_id: str
) -> bool:
    """Quita el vínculo fuente↔producto. True si borró alguna fila."""
    ensure_schema()
    sk = (source_key or "").strip()
    ct = (consumer_type or "").strip()
    cid = (consumer_id or "").strip()
    if not sk or not ct or not cid:
        return False
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                DELETE FROM {ADMIN_SCHEMA}.source_consumer
                 WHERE source_key = %s
                   AND consumer_type = %s
                   AND consumer_id = %s
                """,
                (sk, ct, cid),
            )
            deleted = cur.rowcount > 0
        conn.commit()
    return deleted


def upsert_source(
    *,
    source_key: str,
    source_name: str,
    source_type: str = "OTHER",
    publisher: Optional[str] = None,
    source_url: Optional[str] = None,
    requires_temporality: bool = True,
    enabled: bool = True,
    frequency_type: str = "ANNUAL",
    policy_mode: str = "calendar",
    expected_release_month: Optional[int] = None,
    expected_release_day: Optional[int] = None,
    grace_period_days: int = 14,
    upcoming_window_days: int = 30,
) -> Dict[str, Any]:
    """Alta o actualización de fuente + política temporal."""
    ensure_schema()
    sk = (source_key or "").strip().lower().replace(" ", "_")
    name = (source_name or "").strip()
    if not sk or not name:
        raise ValueError("SOURCE_KEY_AND_NAME_REQUIRED")
    if not sk.replace("_", "").isalnum():
        raise ValueError("SOURCE_KEY_INVALID")
    mode = (policy_mode or "calendar").strip().lower()
    if mode not in ("calendar", "irregular", "exempt", "manual"):
        raise ValueError(f"POLICY_MODE_INVALID:{mode}")
    freq = (frequency_type or "ANNUAL").strip().upper()
    if mode == "irregular":
        freq = "IRREGULAR"
        expected_release_month = None
        expected_release_day = None
    elif mode == "exempt":
        freq = "NONE"
        expected_release_month = None
        expected_release_day = None
    elif mode == "calendar":
        if freq not in (
            "ANNUAL",
            "BIENNIAL",
            "QUARTERLY",
            "MONTHLY",
            "QUINQUENNIAL",
            "DECENNIAL",
        ):
            freq = "ANNUAL"
        if freq in ("MONTHLY", "QUARTERLY"):
            expected_release_month = None
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_catalog (
                  source_key, source_name, source_type, publisher, source_url,
                  requires_temporality, enabled
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_key) DO UPDATE SET
                  source_name = EXCLUDED.source_name,
                  source_type = EXCLUDED.source_type,
                  publisher = EXCLUDED.publisher,
                  source_url = EXCLUDED.source_url,
                  requires_temporality = EXCLUDED.requires_temporality,
                  enabled = EXCLUDED.enabled,
                  updated_at = NOW()
                """,
                (
                    sk,
                    name,
                    (source_type or "OTHER").strip() or "OTHER",
                    (publisher or "").strip() or None,
                    (source_url or "").strip() or None,
                    bool(requires_temporality),
                    bool(enabled),
                ),
            )
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_temporal_policy (
                  source_key, frequency_type, policy_mode,
                  expected_release_month, expected_release_day,
                  grace_period_days, upcoming_window_days
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_key) DO UPDATE SET
                  frequency_type = EXCLUDED.frequency_type,
                  policy_mode = EXCLUDED.policy_mode,
                  expected_release_month = EXCLUDED.expected_release_month,
                  expected_release_day = EXCLUDED.expected_release_day,
                  grace_period_days = EXCLUDED.grace_period_days,
                  upcoming_window_days = EXCLUDED.upcoming_window_days,
                  updated_at = NOW()
                """,
                (
                    sk,
                    freq,
                    mode,
                    expected_release_month,
                    expected_release_day,
                    int(grace_period_days or 14),
                    int(upcoming_window_days or 30),
                ),
            )
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_instance_state
                  (source_key, status, status_reason, alert_key)
                VALUES (%s, 'TEMPORALITY_MISSING',
                        'La temporalidad de este insumo no está registrada',
                        %s)
                ON CONFLICT (source_key) DO NOTHING
                """,
                (sk, f"{sk}:missing"),
            )
        conn.commit()
    return get_source(sk) or {"source_key": sk, "source_name": name}


def upsert_state(
    source_key: str,
    *,
    status: str,
    status_reason: str,
    alert_key: str,
    next_review_at: Optional[date] = None,
    active_edition_id: Optional[int] = None,
    last_reviewed_at: Optional[datetime] = None,
    last_reviewed_by: Optional[int] = None,
) -> None:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_instance_state (
                  source_key, active_edition_id, status, status_reason,
                  next_review_at, last_reviewed_at, last_reviewed_by,
                  alert_key, computed_at, updated_at
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW()
                )
                ON CONFLICT (source_key) DO UPDATE SET
                  active_edition_id = COALESCE(
                    EXCLUDED.active_edition_id,
                    {ADMIN_SCHEMA}.source_instance_state.active_edition_id
                  ),
                  status = EXCLUDED.status,
                  status_reason = EXCLUDED.status_reason,
                  next_review_at = EXCLUDED.next_review_at,
                  last_reviewed_at = COALESCE(
                    EXCLUDED.last_reviewed_at,
                    {ADMIN_SCHEMA}.source_instance_state.last_reviewed_at
                  ),
                  last_reviewed_by = COALESCE(
                    EXCLUDED.last_reviewed_by,
                    {ADMIN_SCHEMA}.source_instance_state.last_reviewed_by
                  ),
                  alert_key = EXCLUDED.alert_key,
                  computed_at = NOW(),
                  updated_at = NOW()
                """,
                (
                    source_key,
                    active_edition_id,
                    status,
                    status_reason,
                    next_review_at,
                    last_reviewed_at,
                    last_reviewed_by,
                    alert_key,
                ),
            )
        conn.commit()


def set_active_edition(source_key: str, edition_id: int) -> None:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE {ADMIN_SCHEMA}.source_instance_state
                   SET active_edition_id = %s, updated_at = NOW()
                 WHERE source_key = %s
                """,
                (edition_id, source_key),
            )
            if cur.rowcount == 0:
                cur.execute(
                    f"""
                    INSERT INTO {ADMIN_SCHEMA}.source_instance_state
                      (source_key, active_edition_id, status, alert_key)
                    VALUES (%s, %s, 'CURRENT', %s)
                    """,
                    (source_key, edition_id, f"{source_key}:e{edition_id}"),
                )
        conn.commit()


def insert_edition(
    *,
    source_key: str,
    edition_label: str,
    reference_period_label: Optional[str] = None,
    reference_period_start: Optional[date] = None,
    reference_period_end: Optional[date] = None,
    publication_date: Optional[date] = None,
    refresh_version_id: Optional[int] = None,
    source_url_at_load: Optional[str] = None,
    temporal_notes: Optional[str] = None,
    pending_incorporation: bool = False,
    created_by: Optional[int] = None,
) -> Dict[str, Any]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_edition (
                  source_key, reference_period_start, reference_period_end,
                  reference_period_label, edition_label, publication_date,
                  refresh_version_id, source_url_at_load, temporal_notes,
                  pending_incorporation, created_by
                ) VALUES (
                  %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                RETURNING *
                """,
                (
                    source_key,
                    reference_period_start,
                    reference_period_end,
                    reference_period_label,
                    edition_label,
                    publication_date,
                    refresh_version_id,
                    source_url_at_load,
                    temporal_notes,
                    pending_incorporation,
                    created_by,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return _row(row) or {}


def insert_review(
    *,
    source_key: str,
    action: str,
    comment: Optional[str] = None,
    evidence_url: Optional[str] = None,
    edition_id: Optional[int] = None,
    next_review_at: Optional[date] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_review (
                  source_key, action, edition_id, comment, evidence_url,
                  next_review_at, user_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    source_key,
                    action,
                    edition_id,
                    comment,
                    evidence_url,
                    next_review_at,
                    user_id,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return _row(row) or {}


def list_reviews(*, source_key: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    ensure_schema()
    limit = max(1, min(200, int(limit or 50)))
    with get_db() as conn:
        with conn.cursor() as cur:
            if source_key:
                cur.execute(
                    f"""
                    SELECT * FROM {ADMIN_SCHEMA}.source_review
                     WHERE source_key = %s
                     ORDER BY created_at DESC
                     LIMIT %s
                    """,
                    ((source_key or "").strip(), limit),
                )
            else:
                cur.execute(
                    f"""
                    SELECT * FROM {ADMIN_SCHEMA}.source_review
                     ORDER BY created_at DESC
                     LIMIT %s
                    """,
                    (limit,),
                )
            return [_row(r) or {} for r in (cur.fetchall() or [])]


def dismiss_alert(user_id: int, alert_key: str, source_key: Optional[str] = None) -> None:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.freshness_dismissal
                  (user_id, alert_key, source_key)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, alert_key) DO UPDATE SET
                  dismissed_at = NOW(),
                  source_key = COALESCE(EXCLUDED.source_key,
                    {ADMIN_SCHEMA}.freshness_dismissal.source_key)
                """,
                (user_id, alert_key, source_key),
            )
        conn.commit()


def list_dismissed_keys(user_id: int) -> List[str]:
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT alert_key FROM {ADMIN_SCHEMA}.freshness_dismissal
                 WHERE user_id = %s
                """,
                (user_id,),
            )
            return [str(r["alert_key"]) for r in (cur.fetchall() or [])]


DEFAULT_BANNER_TITLE = "Revisión de actualización de información"
DEFAULT_BANNER_TEXT = (
    "Uno o más insumos utilizados por AMIGO alcanzaron su fecha de revisión. "
    "La información continúa disponible; consulte el detalle para verificar "
    "si existe una edición más reciente."
)
DEFAULT_BANNER_DETAIL_HINT = (
    "Cerrar este aviso solo lo oculta en esta visita; no actualiza los insumos. "
    "Si considera que corresponde una revisión o una edición más reciente, "
    "contacte al administrador del sitio para solicitar la actualización "
    "del o de los insumos señalados."
)


def get_banner_settings() -> Dict[str, Any]:
    """Textos del banner SVTI de esta instancia (BD de entidad)."""
    ensure_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT title, body_text, detail_hint, updated_at, updated_by
                  FROM {ADMIN_SCHEMA}.vigencia_banner_settings
                 WHERE id = 1
                """
            )
            row = cur.fetchone()
    if not row:
        return {
            "title": DEFAULT_BANNER_TITLE,
            "text": DEFAULT_BANNER_TEXT,
            "detail_hint": DEFAULT_BANNER_DETAIL_HINT,
            "updated_at": None,
            "updated_by": None,
            "is_default": True,
        }
    data = _row(row) or {}
    return {
        "title": data.get("title") or DEFAULT_BANNER_TITLE,
        "text": data.get("body_text") or DEFAULT_BANNER_TEXT,
        "detail_hint": data.get("detail_hint") or DEFAULT_BANNER_DETAIL_HINT,
        "updated_at": data.get("updated_at"),
        "updated_by": data.get("updated_by"),
        "is_default": False,
    }


def upsert_banner_settings(
    *,
    title: str,
    text: str,
    detail_hint: str,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    ensure_schema()
    title_s = (title or "").strip() or DEFAULT_BANNER_TITLE
    text_s = (text or "").strip() or DEFAULT_BANNER_TEXT
    hint_s = (detail_hint or "").strip() or DEFAULT_BANNER_DETAIL_HINT
    if len(title_s) > 200:
        raise ValueError("TITLE_TOO_LONG")
    if len(text_s) > 800:
        raise ValueError("TEXT_TOO_LONG")
    if len(hint_s) > 2000:
        raise ValueError("HINT_TOO_LONG")
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.vigencia_banner_settings
                  (id, title, body_text, detail_hint, updated_at, updated_by)
                VALUES (1, %s, %s, %s, NOW(), %s)
                ON CONFLICT (id) DO UPDATE SET
                  title = EXCLUDED.title,
                  body_text = EXCLUDED.body_text,
                  detail_hint = EXCLUDED.detail_hint,
                  updated_at = NOW(),
                  updated_by = EXCLUDED.updated_by
                """,
                (title_s, text_s, hint_s, user_id),
            )
        conn.commit()
    return get_banner_settings()


def attach_version_meta(version_id: int, meta: Dict[str, Any]) -> None:
    """Fusiona meta JSONB en data_refresh_versions."""
    ensure_schema()
    import json

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                   SET meta = COALESCE(meta, '{{}}'::jsonb) || %s::jsonb
                 WHERE id = %s
                """,
                (json.dumps(meta), version_id),
            )
        conn.commit()


def parse_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value).strip()[:10]
    return date.fromisoformat(text)
