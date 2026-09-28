"""Escritura atómica de martin.yaml."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict

# Martin interpola ${VAR} en el YAML crudo; entre comillas lo trata como DSN literal.
_ENV_PLACEHOLDER = re.compile(r"^\$\{[A-Z][A-Z0-9_]*\}$")

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore


class _MartinDumper(yaml.SafeDumper if yaml is not None else object):  # type: ignore[misc]
    pass


if yaml is not None:

    def _str_representer(dumper, data):
        if _ENV_PLACEHOLDER.match(data):
            style = None
        elif any(tok in data for tok in ("{", "}", "://", "#")):
            style = '"'
        else:
            style = None
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)

    _MartinDumper.add_representer(str, _str_representer)


def write_martin_yaml(path: str | Path, config: Dict[str, Any]) -> Path:
    if yaml is None:
        raise RuntimeError("PyYAML no instalado")
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    header = str(config.pop("_header_comment", "") or "")
    body = yaml.dump(
        config,
        Dumper=_MartinDumper,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
    )
    content = f"{header}{body}"
    tmp = out.with_suffix(out.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(out)
    except OSError:
        # Docker Desktop (Windows): bind-mount de un solo archivo impide rename atómico.
        out.write_text(content, encoding="utf-8")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return out
