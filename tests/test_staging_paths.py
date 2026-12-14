"""Staging sin nombres genéricos nuevos (revisión 3.5): guardia de rutas compartidas."""

from __future__ import annotations

import re
from pathlib import Path

# Rutas compartidas por fuente que ya existían antes de la guardia (auditoría 2026-12-14,
# documentada en docs/OC/revision-implementacion-watchers.md §3.5). Son archivos de
# progreso/reporte, paquetes o carpetas de descarga cuyos archivos llevan la entidad en el
# nombre; el historial se filtra por instancia desde 3.4. Se cierran con B7 o son transitorias.
KNOWN_SHARED = frozenset(
    {
        # Progreso / reportes / paquetes (transitorios)
        "packages",
        "exports",
        "download_progress.json",
        "deliver_progress.json",
        "deliver_reports",
        "pipeline_progress.json",
        "package_progress.json",
        # Historial (filtrado por instancia desde 3.4)
        "run_history",
        # Carpetas de descarga por fuente (los archivos incluyen entidad/año)
        "marginacion",
        "clues",
        "denue",
        "aps",
        "ageeml",
        "inst_admin",
        "hab_policia",
        "cpv_crecimiento",
        "cpv_escolaridad",
        "ce_caracteristicas_economicas",
        "edr_defunciones",
        "cpv_analfabetismo",
        "cpv_edad_mediana",
        "rsu",
        "iter_localidades",
        "inv_manzanas",
        "amca_superficie",
        "rnc",
        "pobreza",
        "rezago",
        "cpv_participacion_vivh",
        "enr_nacimientos",
        "inv_publica",
        "cpv_servicios_vivh",
        "cpv_poblacion",
        "cpv_poblacion_ocupada",
        "iter_csv",
    }
)

_CALL = re.compile(r"staging_root\([^)]*\)\s*/\s*[\"']([^\"']+)[\"']")


def test_staging_root_is_namespaced_per_instance(tmp_path, monkeypatch):
    from amigo.session_instance import instance_scope
    from inegi_watcher import download

    monkeypatch.setattr(download, "data_root", lambda: tmp_path)
    monkeypatch.delenv(download.STAGING_ENV, raising=False)
    monkeypatch.setattr(
        "amigo.martin.instances.impl_database_name", lambda: "AMIGO-12-GRO"
    )
    base = tmp_path / "denue" / "staging"

    # Sin sesión → impl; con sesión federada → su propia carpeta.
    assert download.staging_root("denue") == base / "impl"
    with instance_scope("amigo_17_mor"):
        assert download.staging_root("denue") == base / "amigo_17_mor"

    # La impl conserva la lectura del layout viejo mientras exista...
    base.mkdir(parents=True)
    with instance_scope("amigo_12_gro"):
        assert download.staging_root("denue") == base
    # ...pero gana su carpeta nueva si ya existe.
    (base / "amigo_12_gro").mkdir()
    with instance_scope("amigo_12_gro"):
        assert download.staging_root("denue") == base / "amigo_12_gro"
    # Una federada nunca cae al layout viejo.
    with instance_scope("amigo_17_mor"):
        assert download.staging_root("denue") == base / "amigo_17_mor"


def test_staging_paths_are_instance_safe():
    root = Path(__file__).resolve().parents[1] / "inegi_watcher"
    hits = []
    for py in root.rglob("*.py"):
        for n, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            for name in _CALL.findall(line):
                if name not in KNOWN_SHARED:
                    hits.append(f"{py.relative_to(root)}:{n}: staging_root() / {name!r}")
    assert hits == [], (
        "Ruta compartida nueva bajo staging_root; usa artifact_dir(), *_staging_dir() "
        "o instance_staging_root():\n" + "\n".join(hits)
    )
