"""GroSIG Martin bootstrap — catálogo explícito y rol grosig_martin (Fase A)."""

__all__ = [
    "run_bootstrap",
    "regenerate_martin_config",
    "publish_table_to_martin",
]


def __getattr__(name: str):
    if name == "run_bootstrap":
        from amigo.martin.bootstrap import run_bootstrap

        return run_bootstrap
    if name == "regenerate_martin_config":
        from amigo.martin.publisher import regenerate_martin_config

        return regenerate_martin_config
    if name == "publish_table_to_martin":
        from amigo.martin.publisher import publish_table_to_martin

        return publish_table_to_martin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def reconcile_martin_catalog(**kwargs):
    from amigo.martin.tile_publication import reconcile_all

    return reconcile_all(**kwargs)
