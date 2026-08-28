CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS geo;
CREATE SCHEMA IF NOT EXISTS indicadores;
CREATE SCHEMA IF NOT EXISTS explorador;
CREATE SCHEMA IF NOT EXISTS atlas_admin;
CREATE SCHEMA IF NOT EXISTS atlas_staging;
CREATE SCHEMA IF NOT EXISTS sistema;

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
