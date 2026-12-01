"""DDL + seed SVTI (idempotente, al estilo data_refresh.versions)."""

from __future__ import annotations

import logging
from typing import Any

from auth.users import ADMIN_SCHEMA
from database import get_db

logger = logging.getLogger(__name__)

# Por connection_key / instancia: un bool global impedía sembrar MOR tras GRO.
_ENSURED_KEYS: set[str] = set()

def _irregular_policy() -> dict:
    return {
        "frequency_type": "IRREGULAR",
        "policy_mode": "irregular",
        "expected_release_month": None,
        "expected_release_day": None,
        "grace_period_days": 14,
        "upcoming_window_days": 30,
    }


def _static_exempt_policy() -> dict:
    """Insumos de largo plazo sin ciclo de actualización (curvas, clima, etc.)."""
    return {
        "frequency_type": "NONE",
        "policy_mode": "exempt",
        "expected_release_month": None,
        "expected_release_day": None,
        "grace_period_days": 0,
        "upcoming_window_days": 0,
    }


# Catálogo data-driven: fuentes + consumidores (capas/tablas/indicadores del Visor).
PILOT_SOURCES = [
    {
        "source_key": "denue",
        "source_name": "DENUE — Directorio Estadístico Nacional de Unidades Económicas",
        "source_type": "STATISTICAL",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/app/mapa/denue/",
        "requires_temporality": True,
        "policy": {
            "frequency_type": "ANNUAL",
            "policy_mode": "calendar",
            "expected_release_month": 5,
            "expected_release_day": 1,
            "grace_period_days": 14,
            "upcoming_window_days": 30,
        },
        "consumers": [
            ("table", "c_denue"),
            ("indicator", "eco_unidades_economicas"),
            ("layer", "denue_rastros"),
            ("layer", "denue_gasolinerias"),
            ("layer", "denue_gaseras"),
            ("layer", "denue_escuelas"),
            ("layer", "denue_hospitales"),
            ("layer", "denue_museos"),
            ("layer", "denue_cementerios"),
            ("layer", "denue_iglesias"),
        ],
    },
    {
        "source_key": "marco_geoestadistico",
        "source_name": "Marco Geoestadístico",
        "source_type": "GEOGRAPHIC",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/temas/mg/",
        "requires_temporality": True,
        "policy": {
            "frequency_type": "ANNUAL",
            "policy_mode": "calendar",
            "expected_release_month": 12,
            "expected_release_day": 1,
            "grace_period_days": 14,
            "upcoming_window_days": 30,
        },
        "consumers": [
            ("table", "c_loc_punto"),
            ("table", "c_l"),
            ("table", "c_col_ase"),
            ("table", "c_a"),
            ("table", "c_ar"),
            ("table", "c_m"),
            ("table", "c_e"),
            ("layer", "locspunto"),
            ("layer", "locsatlas"),
            ("layer", "colonias"),
            ("layer", "ageb_urbanas"),
            ("layer", "ageb_rurales"),
            ("layer", "manzanas"),
            ("layer", "vialidades"),
        ],
    },
    {
        "source_key": "rnc",
        "source_name": "Red Nacional de Caminos (RNC)",
        "source_type": "GEOGRAPHIC",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/app/mapa/rnc/",
        "requires_temporality": True,
        "policy": {
            "frequency_type": "ANNUAL",
            "policy_mode": "calendar",
            "expected_release_month": 12,
            "expected_release_day": 1,
            "grace_period_days": 14,
            "upcoming_window_days": 30,
        },
        "consumers": [
            ("table", "c_rnc"),
            ("table", "c_rnc_loc"),
            ("layer", "rnc"),
            ("layer", "rnc_loc"),
        ],
    },
    {
        "source_key": "clues",
        "source_name": "CLUES — Catálogo de establecimientos de salud",
        "source_type": "STATISTICAL",
        "publisher": "SSA / DGIS",
        "source_url": "http://www.dgis.salud.gob.mx/contenidos/sinais/s_clues.html",
        "requires_temporality": True,
        "policy": _irregular_policy(),
        "consumers": [
            ("table", "c_clues"),
            ("layer", "clues"),
            ("indicator", "socio_unidades_medicas"),
        ],
    },
    {
        "source_key": "censos_conteos",
        "source_name": "Censos y Conteos de Población y Vivienda",
        "source_type": "STATISTICAL",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "requires_temporality": True,
        "policy": {
            # Censo de Población y Vivienda: cada 10 años.
            "frequency_type": "DECENNIAL",
            "policy_mode": "calendar",
            "expected_release_month": 3,
            "expected_release_day": 1,
            "grace_period_days": 90,
            "upcoming_window_days": 180,
        },
        "consumers": [
            ("indicator", "socio_poblacion"),
            ("indicator", "socio_crecimiento"),
            ("indicator", "socio_edad_mediana"),
            ("indicator", "socio_escolaridad"),
            ("indicator", "socio_analfabetismo"),
            ("indicator", "viv_participacion_vivh"),
            ("indicator", "viv_servicios_vivh"),
            ("indicator", "eco_poblacion_ocupada"),
        ],
    },
    {
        "source_key": "registros_vitales",
        "source_name": "Estadísticas de natalidad y mortalidad",
        "source_type": "STATISTICAL",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/programas/natalidad/",
        "requires_temporality": True,
        "policy": _irregular_policy(),
        "consumers": [
            ("indicator", "socio_nacimientos"),
            ("indicator", "socio_defunciones"),
        ],
    },
    {
        "source_key": "censos_economicos",
        "source_name": "Censos Económicos (SAIC)",
        "source_type": "STATISTICAL",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/app/saic/",
        "requires_temporality": True,
        "policy": {
            # Censos Económicos: cada 5 años.
            "frequency_type": "QUINQUENNIAL",
            "policy_mode": "calendar",
            "expected_release_month": 7,
            "expected_release_day": 1,
            "grace_period_days": 60,
            "upcoming_window_days": 120,
        },
        "consumers": [
            ("indicator", "eco_caracteristicas_economicas"),
        ],
    },
    {
        "source_key": "gobierno_municipal",
        "source_name": "Censos nacionales de gobiernos municipales",
        "source_type": "STATISTICAL",
        "publisher": "INEGI",
        "source_url": "https://www.inegi.org.mx/programas/cngmd/",
        "requires_temporality": True,
        "policy": _irregular_policy(),
        "consumers": [
            ("indicator", "gov_inversion_publica"),
            ("indicator", "gov_instituciones_admin_publica"),
            ("indicator", "gov_habitantes_por_policia"),
        ],
    },
    {
        "source_key": "inventario_servicios",
        "source_name": "Inventario de servicios e infraestructura local",
        "source_type": "GEOGRAPHIC",
        "publisher": "Entidad / dependencias locales",
        "source_url": None,
        "requires_temporality": True,
        "policy": _irregular_policy(),
        "consumers": [
            ("table", "c_agua_sanea"),
            ("table", "c_residuo_solido"),
            ("table", "c_sip_esp_rec"),
            ("layer", "saneamiento_agua"),
            ("layer", "residuo_solido"),
            ("layer", "sip_esp_rec"),
        ],
    },
    {
        "source_key": "medio_fisico",
        "source_name": "Medio físico (uso de suelo, hidrografía, relieve, clima)",
        "source_type": "GEOGRAPHIC",
        "publisher": "INEGI / CONABIO / entidad",
        "source_url": "https://www.inegi.org.mx/",
        # Curvas de nivel, uso de suelo, clima, hidrografía: insumos de largo plazo
        # sin ciclo fijo de actualización → sin temporalidad / sin alertas.
        "requires_temporality": False,
        "policy": _static_exempt_policy(),
        "consumers": [
            ("table", "usosuelo"),
            ("table", "hcorrientes"),
            ("table", "hcuerpos"),
            ("table", "curnivel"),
            ("table", "clima"),
            ("layer", "uso_suelo"),
            ("layer", "hidro_corrientes"),
            ("layer", "hidro_cuerpos"),
            ("layer", "curvas_nivel"),
            ("layer", "clima"),
            ("indicator", "eco_superficie_agricultura"),
        ],
    },
    {
        "source_key": "division_regional",
        "source_name": "División regional estatal",
        "source_type": "GEOGRAPHIC",
        "publisher": "Entidad federativa",
        "source_url": None,
        "requires_temporality": False,
        "policy": _static_exempt_policy(),
        "consumers": [
            ("table", "c_regiones"),
            ("table", "c_regiones8"),
            ("layer", "regiones"),
            ("layer", "regiones8"),
            ("indicator", "geo_superficie_comparativa"),
        ],
    },
]


def _schema_scope_key() -> str:
    try:
        from amigo.session_instance import get_instance_key

        return (get_instance_key() or "").strip() or "__default__"
    except Exception:  # noqa: BLE001
        return "__default__"


def ensure_schema(*, force: bool = False) -> None:
    key = _schema_scope_key()
    if not force and key in _ENSURED_KEYS:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {ADMIN_SCHEMA}")
            _create_tables(cur)
            _seed(cur)
        conn.commit()
    _ENSURED_KEYS.add(key)
    logger.info("SVTI schema listo en %s (scope=%s)", ADMIN_SCHEMA, key)


def _create_tables(cur: Any) -> None:
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_catalog (
          source_key            TEXT PRIMARY KEY,
          source_name           TEXT NOT NULL,
          source_type           TEXT NOT NULL DEFAULT 'OTHER',
          publisher             TEXT,
          source_url            TEXT,
          requires_temporality  BOOLEAN NOT NULL DEFAULT TRUE,
          enabled               BOOLEAN NOT NULL DEFAULT TRUE,
          created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_temporal_policy (
          source_key              TEXT PRIMARY KEY
            REFERENCES {ADMIN_SCHEMA}.source_catalog(source_key) ON DELETE CASCADE,
          frequency_type          TEXT NOT NULL DEFAULT 'ANNUAL',
          policy_mode             TEXT NOT NULL DEFAULT 'calendar',
          expected_release_month  INT,
          expected_release_day    INT,
          grace_period_days       INT NOT NULL DEFAULT 14,
          upcoming_window_days    INT NOT NULL DEFAULT 30,
          review_interval_days    INT,
          updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    # Quitar CHECK antiguo de frequency_type (si existía) para permitir quinquenio/decenio.
    cur.execute(
        f"""
        DO $$
        DECLARE r RECORD;
        BEGIN
          FOR r IN
            SELECT c.conname
              FROM pg_constraint c
              JOIN pg_class t ON t.oid = c.conrelid
              JOIN pg_namespace n ON n.oid = t.relnamespace
             WHERE n.nspname = '{ADMIN_SCHEMA}'
               AND t.relname = 'source_temporal_policy'
               AND c.contype = 'c'
               AND pg_get_constraintdef(c.oid) ILIKE '%frequency_type%'
          LOOP
            EXECUTE format(
              'ALTER TABLE {ADMIN_SCHEMA}.source_temporal_policy DROP CONSTRAINT IF EXISTS %I',
              r.conname
            );
          END LOOP;
        END $$;
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_edition (
          id                      BIGSERIAL PRIMARY KEY,
          source_key              TEXT NOT NULL
            REFERENCES {ADMIN_SCHEMA}.source_catalog(source_key) ON DELETE CASCADE,
          reference_period_start  DATE,
          reference_period_end    DATE,
          reference_period_label  TEXT,
          edition_label           TEXT NOT NULL,
          publication_date        DATE,
          loaded_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          refresh_version_id      BIGINT,
          source_url_at_load      TEXT,
          temporal_notes          TEXT,
          pending_incorporation   BOOLEAN NOT NULL DEFAULT FALSE,
          created_by              INT,
          created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cur.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_source_edition_source
          ON {ADMIN_SCHEMA}.source_edition (source_key, created_at DESC)
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_instance_state (
          source_key            TEXT PRIMARY KEY
            REFERENCES {ADMIN_SCHEMA}.source_catalog(source_key) ON DELETE CASCADE,
          active_edition_id     BIGINT
            REFERENCES {ADMIN_SCHEMA}.source_edition(id) ON DELETE SET NULL,
          status                TEXT NOT NULL DEFAULT 'TEMPORALITY_MISSING',
          status_reason         TEXT,
          next_review_at        DATE,
          last_reviewed_at      TIMESTAMPTZ,
          last_reviewed_by      INT,
          alert_key             TEXT,
          computed_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_consumer (
          id              BIGSERIAL PRIMARY KEY,
          source_key      TEXT NOT NULL
            REFERENCES {ADMIN_SCHEMA}.source_catalog(source_key) ON DELETE CASCADE,
          consumer_type   TEXT NOT NULL,
          consumer_id     TEXT NOT NULL,
          UNIQUE (source_key, consumer_type, consumer_id)
        )
        """
    )
    cur.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_source_consumer_lookup
          ON {ADMIN_SCHEMA}.source_consumer (consumer_type, consumer_id)
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.source_review (
          id              BIGSERIAL PRIMARY KEY,
          source_key      TEXT NOT NULL
            REFERENCES {ADMIN_SCHEMA}.source_catalog(source_key) ON DELETE CASCADE,
          action          TEXT NOT NULL,
          edition_id      BIGINT
            REFERENCES {ADMIN_SCHEMA}.source_edition(id) ON DELETE SET NULL,
          comment         TEXT,
          evidence_url    TEXT,
          next_review_at  DATE,
          user_id         INT,
          created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cur.execute(
        f"""
        CREATE INDEX IF NOT EXISTS idx_source_review_source
          ON {ADMIN_SCHEMA}.source_review (source_key, created_at DESC)
        """
    )
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.freshness_dismissal (
          id              BIGSERIAL PRIMARY KEY,
          user_id         INT NOT NULL,
          alert_key       TEXT NOT NULL,
          source_key      TEXT,
          dismissed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          UNIQUE (user_id, alert_key)
        )
        """
    )
    # Una fila por instancia (BD de entidad): textos del banner del portal.
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.vigencia_banner_settings (
          id            SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
          title         TEXT NOT NULL,
          body_text     TEXT NOT NULL,
          detail_hint   TEXT NOT NULL,
          updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          updated_by    INT
        )
        """
    )
    cur.execute(
        """
        SELECT 1
          FROM information_schema.tables
         WHERE table_schema = %s
           AND table_name = 'data_refresh_versions'
        """,
        (ADMIN_SCHEMA,),
    )
    if cur.fetchone():
        cur.execute(
            f"""
            ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
              ADD COLUMN IF NOT EXISTS meta JSONB
            """
        )


def _seed(cur: Any) -> None:
    for src in PILOT_SOURCES:
        cur.execute(
            f"""
            INSERT INTO {ADMIN_SCHEMA}.source_catalog (
              source_key, source_name, source_type, publisher, source_url,
              requires_temporality, enabled
            ) VALUES (%s, %s, %s, %s, %s, %s, TRUE)
            ON CONFLICT (source_key) DO UPDATE SET
              source_name = EXCLUDED.source_name,
              source_type = EXCLUDED.source_type,
              publisher = EXCLUDED.publisher,
              source_url = EXCLUDED.source_url,
              requires_temporality = EXCLUDED.requires_temporality,
              enabled = TRUE,
              updated_at = NOW()
            """,
            (
                src["source_key"],
                src["source_name"],
                src["source_type"],
                src["publisher"],
                src["source_url"],
                src["requires_temporality"],
            ),
        )
        pol = src["policy"]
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
                src["source_key"],
                pol["frequency_type"],
                pol["policy_mode"],
                pol["expected_release_month"],
                pol["expected_release_day"],
                pol["grace_period_days"],
                pol["upcoming_window_days"],
            ),
        )
        for ctype, cid in src["consumers"]:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.source_consumer
                  (source_key, consumer_type, consumer_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (source_key, consumer_type, consumer_id) DO NOTHING
                """,
                (src["source_key"], ctype, cid),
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
            (src["source_key"], f"{src['source_key']}:missing"),
        )
    # Textos del banner: solo insertar si aún no hay fila (no pisar personalización).
    cur.execute(
        f"""
        INSERT INTO {ADMIN_SCHEMA}.vigencia_banner_settings
          (id, title, body_text, detail_hint)
        VALUES (1, %s, %s, %s)
        ON CONFLICT (id) DO NOTHING
        """,
        (
            "Revisión de actualización de información",
            (
                "Uno o más insumos utilizados por AMIGO alcanzaron su fecha de revisión. "
                "La información continúa disponible; consulte el detalle para verificar "
                "si existe una edición más reciente."
            ),
            (
                "Cerrar este aviso solo lo oculta en esta visita; no actualiza los insumos. "
                "Si considera que corresponde una revisión o una edición más reciente, "
                "contacte al administrador del sitio para solicitar la actualización "
                "del o de los insumos señalados."
            ),
        ),
    )
