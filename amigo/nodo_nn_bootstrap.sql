CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE SCHEMA IF NOT EXISTS geo;
CREATE SCHEMA IF NOT EXISTS indicadores;
CREATE SCHEMA IF NOT EXISTS explorador;
CREATE SCHEMA IF NOT EXISTS atlas_admin;
CREATE SCHEMA IF NOT EXISTS atlas_staging;
CREATE SCHEMA IF NOT EXISTS sistema;
CREATE SCHEMA IF NOT EXISTS tiles;
-- Copias restaurables del Data Refresh (capas e indicadores). Sin GRANT a Martin.
CREATE SCHEMA IF NOT EXISTS dr_versiones;

CREATE TABLE IF NOT EXISTS atlas_admin.users (
  id            SERIAL PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name  TEXT,
  role          TEXT NOT NULL DEFAULT 'visor_admin'
                CHECK (role IN ('visor_admin', 'viewer')),
  active        BOOLEAN NOT NULL DEFAULT TRUE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  last_login    TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS atlas_admin.catalog_audit (
  id          BIGSERIAL PRIMARY KEY,
  user_id     INT REFERENCES atlas_admin.users(id),
  action      TEXT NOT NULL,
  layer_id    TEXT,
  before_json JSONB,
  after_json  JSONB,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS atlas_admin.layer_publications (
  id               SERIAL PRIMARY KEY,
  layer_id         TEXT NOT NULL UNIQUE,
  table_name       TEXT NOT NULL,
  published_by     INT REFERENCES atlas_admin.users(id),
  published_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  catalog_snapshot JSONB
);

CREATE TABLE IF NOT EXISTS atlas_admin.geo_layer_lifecycle (
  table_name      TEXT PRIMARY KEY,
  state           TEXT NOT NULL
                  CHECK (state IN (
                    'INGESTED', 'DETECTED', 'CONFIGURING', 'READY',
                    'PUBLISHING', 'PUBLISHED', 'INVALID',
                    'PUBLISH_ERROR', 'DISABLED', 'UNPUBLISHED'
                  )),
  layer_id        TEXT,
  source          TEXT,
  filename        TEXT,
  feature_count   INT,
  geometry_type   TEXT,
  error_message   TEXT,
  metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
  previous_state  TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_by      INT REFERENCES atlas_admin.users(id)
);

CREATE INDEX IF NOT EXISTS idx_geo_layer_lifecycle_state
  ON atlas_admin.geo_layer_lifecycle (state);

-- Versiones Data Refresh (espacial + indicadores.valor). Por instancia; no hereda Guerrero.
CREATE TABLE IF NOT EXISTS atlas_admin.data_refresh_versions (
  id            BIGSERIAL PRIMARY KEY,
  table_name    TEXT NOT NULL,
  backup_table  TEXT NOT NULL UNIQUE,
  job_id        TEXT,
  kind          TEXT NOT NULL DEFAULT 'spatial',
  schema_name   TEXT NOT NULL DEFAULT 'atlas',
  backup_schema TEXT,
  row_count     BIGINT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE atlas_admin.data_refresh_versions
  ADD COLUMN IF NOT EXISTS backup_schema TEXT;

CREATE INDEX IF NOT EXISTS idx_dr_versions_table_created
  ON atlas_admin.data_refresh_versions (table_name, created_at DESC);

-- Estado de watchers por instancia (territorio, programación, last_*). Receta en config/visor/watchers.
CREATE TABLE IF NOT EXISTS atlas_admin.watcher_profile (
  source_id   TEXT PRIMARY KEY,
  state       JSONB NOT NULL DEFAULT '{}'::jsonb,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Jobs de Data Refresh (histórico del Studio). jobs_store.py sigue creándola de forma perezosa.
CREATE TABLE IF NOT EXISTS atlas_admin.data_refresh_jobs (
  id            TEXT PRIMARY KEY,
  user_id       INT,
  target_table  TEXT NOT NULL,
  staging_table TEXT,
  status        TEXT NOT NULL,
  report        JSONB,
  error_message TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_data_refresh_jobs_created
  ON atlas_admin.data_refresh_jobs (created_at DESC);

CREATE TABLE IF NOT EXISTS indicadores.valor (
  valor_id       BIGSERIAL PRIMARY KEY,
  metrica_clave  VARCHAR NOT NULL,
  nivel          VARCHAR NOT NULL,
  cve_ent        CHAR(2) NOT NULL,
  cve_mun        CHAR(3),
  periodo        VARCHAR,
  valor          TEXT,
  carga_id       BIGINT
);

CREATE INDEX IF NOT EXISTS idx_valor_territorio
  ON indicadores.valor (cve_ent, cve_mun, metrica_clave);

CREATE TABLE IF NOT EXISTS explorador.municipio_resumen (
  cve_ent CHAR(2) NOT NULL,
  cve_mun CHAR(3) NOT NULL,
  PRIMARY KEY (cve_ent, cve_mun)
);

CREATE TABLE IF NOT EXISTS explorador.municipio_conteos (
  cve_ent CHAR(2) NOT NULL,
  cve_mun CHAR(3) NOT NULL,
  n_localidades INTEGER,
  n_denue INTEGER,
  updated_at TIMESTAMPTZ,
  PRIMARY KEY (cve_ent, cve_mun)
);
