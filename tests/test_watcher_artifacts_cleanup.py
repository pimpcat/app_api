"""Baja de instancia: limpieza de staging, run-all e historial (revisión 3.6)."""

from __future__ import annotations

import json


def _mk(tmp):
    root = tmp / "inegi_watcher"
    (root / "denue" / "staging" / "17_morelos").mkdir(parents=True)
    (root / "denue" / "staging" / "17_morelos" / "a.zip").write_text("x", encoding="utf-8")
    (root / "denue" / "staging" / "20261101" / "17_morelos" / "pkg").mkdir(parents=True)
    (root / "clues" / "staging" / "12_guerrero").mkdir(parents=True)
    (root / "denue" / "staging" / "amigo_17_mor" / "20261101" / "17_morelos").mkdir(parents=True)
    (root / "inv_manzanas" / "staging" / "inv_manzanas").mkdir(parents=True)
    (root / "inv_manzanas" / "staging" / "inv_manzanas" / "17_Manzanas_INV2020_shp.zip").write_text("z")
    (root / "inv_manzanas" / "staging" / "inv_manzanas" / "12_Manzanas_INV2020_shp.zip").write_text("z")
    (root / "clues" / "staging" / "amigo_12_gro").mkdir(parents=True)
    (root / "run_all").mkdir()
    (root / "run_all" / "amigo_17_mor.json").write_text("{}", encoding="utf-8")
    (root / "run_all" / "amigo_12_gro.json").write_text("{}", encoding="utf-8")
    hist = root / "denue" / "staging" / "run_history"
    hist.mkdir(parents=True)
    r17 = hist / "run17.json"
    r12 = hist / "run12.json"
    r17.write_text(json.dumps({"run_id": "run17", "instance_key": "amigo_17_mor"}), encoding="utf-8")
    r12.write_text(json.dumps({"run_id": "run12", "instance_key": "amigo_12_gro"}), encoding="utf-8")
    (hist / "index.json").write_text(
        json.dumps(
            {
                "source_id": "denue",
                "runs": [
                    {"run_id": "run17", "instance_key": "amigo_17_mor", "path": str(r17)},
                    {"run_id": "run12", "instance_key": "amigo_12_gro", "path": str(r12)},
                ],
            }
        ),
        encoding="utf-8",
    )
    return root


def test_decommission_removes_watcher_artifacts(tmp_path, monkeypatch):
    from amigo import nodo_decommission as nd
    from inegi_watcher import download, run_history

    root = _mk(tmp_path)
    monkeypatch.setattr(download, "data_root", lambda: root)
    # Hermético: sin el compat legacy/MGN de staging_root (podría apuntar a /data real).
    hermetic = lambda sid=None: root / str(sid or "marco_geoestadistico") / "staging"  # noqa: E731
    monkeypatch.setattr(download, "staging_root", hermetic)
    monkeypatch.setattr(run_history, "staging_root", hermetic)

    plan = nd._watcher_artifacts("17", "amigo_17_mor")
    assert [p.name for p in plan["staging_dirs"]] == [
        "17_morelos",
        "17_morelos",
        "amigo_17_mor",
        "17_Manzanas_INV2020_shp.zip",
    ]
    assert plan["run_all_file"] and plan["run_all_file"].name == "amigo_17_mor.json"
    assert sum(len(v) for v in plan["run_history"].values()) == 1
    # El inventario no borra nada.
    assert (root / "denue" / "staging" / "17_morelos").is_dir()

    out = nd._clean_watcher_artifacts(plan)
    assert len(out["staging_dirs"]) == 4
    assert out["run_history_runs"] == 1
    assert not (root / "denue" / "staging" / "17_morelos").exists()
    assert not (root / "denue" / "staging" / "20261101" / "17_morelos").exists()
    assert not (root / "denue" / "staging" / "amigo_17_mor").exists()
    assert not (root / "inv_manzanas" / "staging" / "inv_manzanas" / "17_Manzanas_INV2020_shp.zip").exists()
    assert not (root / "run_all" / "amigo_17_mor.json").exists()
    # Otra instancia intacta.
    assert (root / "clues" / "staging" / "12_guerrero").is_dir()
    assert (root / "inv_manzanas" / "staging" / "inv_manzanas" / "12_Manzanas_INV2020_shp.zip").is_file()
    assert (root / "clues" / "staging" / "amigo_12_gro").is_dir()
    assert (root / "run_all" / "amigo_12_gro.json").is_file()
    idx = json.loads((root / "denue" / "staging" / "run_history" / "index.json").read_text())
    assert [r["run_id"] for r in idx["runs"]] == ["run12"]
    assert (root / "denue" / "staging" / "run_history" / "run12.json").is_file()
    assert not (root / "denue" / "staging" / "run_history" / "run17.json").exists()
