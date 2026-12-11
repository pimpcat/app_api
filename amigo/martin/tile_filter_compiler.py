"""Compilador seguro de filtros de catálogo → predicado SQL para vistas tiles.*.

No acepta SQL libre del frontend. Operadores Fase B: eq, in (y listas codigo_act / field+values).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$", re.I)

TILE_STRATEGIES = frozenset({"shared", "filtered"})
# filtered_shared = Fase F (aún no)


def normalize_tile_strategy(raw: Any) -> str:
    val = str(raw or "shared").strip().lower()
    if val in TILE_STRATEGIES:
        return val
    return "shared"


def _safe_ident(name: str) -> str:
    raw = (name or "").strip()
    if not raw or not _IDENT_RE.match(raw):
        raise ValueError(f"Columna de filtro inválida: {name!r}")
    return raw.lower()


def _as_code_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        op = str(raw.get("operator") or raw.get("op") or "in").strip().lower()
        if op not in ("in", "eq"):
            raise ValueError(f"Operador no soportado: {op}")
        vals = raw.get("value")
        if op == "eq":
            vals = [vals]
        if not isinstance(vals, (list, tuple)):
            raise ValueError("filter.value debe ser lista para operator=in")
        items = list(vals)
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = [raw]
    out: List[str] = []
    for item in items:
        s = str(item).strip()
        if not s:
            continue
        # Solo dígitos / alfanumérico corto (SCIAN, claves)
        if not re.match(r"^[0-9A-Za-z_\-]{1,32}$", s):
            raise ValueError(f"Valor de filtro no permitido: {s!r}")
        out.append(s)
    if not out:
        raise ValueError("Lista de filtro vacía")
    return out


def compile_catalog_filter(
    filt: Optional[Dict[str, Any]],
    *,
    allowed_columns: Optional[Set[str]] = None,
    codigo_act_direct: bool = False,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """
    Compila ``data.filter`` del catálogo a ``(sql_where, params)``.

    Formas soportadas:
    - ``{"codigo_act": [611112, ...]}``
    - ``{"codigo_act": {"operator": "in", "value": [...]}}``
    - ``{"field": "col", "values": ["a", "b"]}``
    - ``{"field": "col", "operator": "eq", "value": "a"}``

    El SQL usa binds ``%(tf_…)s`` y normaliza ``codigo_act`` a dígitos (paridad buscador).
    ``codigo_act_direct``: comparación directa (usa el btree). Solo es equivalente si
    la columna ya contiene únicamente dígitos; quien construye la vista lo verifica.
    """
    if not isinstance(filt, dict) or not filt:
        return None, {}

    allowed = {c.lower() for c in (allowed_columns or set()) if c}

    if "codigo_act" in filt and filt.get("codigo_act") is not None:
        col = "codigo_act"
        if allowed and col not in allowed:
            raise ValueError(f"Columna no permitida en Attribute Contract: {col}")
        codes = _as_code_list(filt.get("codigo_act"))
        # Normalizar a solo dígitos en SQL (paridad geocoder / SCIAN)
        placeholders: List[str] = []
        params: Dict[str, Any] = {}
        for i, code in enumerate(codes):
            key = f"tf_ca_{i}"
            params[key] = re.sub(r"\D", "", code) or code
            placeholders.append(f"%({key})s")
        if codigo_act_direct:
            sql = f"codigo_act IN ({', '.join(placeholders)})"
        else:
            sql = (
                "regexp_replace(TRIM(BOTH FROM codigo_act::text), '[^0-9]', '', 'g') "
                f"IN ({', '.join(placeholders)})"
            )
        return sql, params

    field = filt.get("field") or filt.get("column")
    if field:
        col = _safe_ident(str(field))
        if allowed and col not in allowed:
            raise ValueError(f"Columna no permitida en Attribute Contract: {col}")
        if "values" in filt:
            values = _as_code_list(filt.get("values"))
        elif "value" in filt or "operator" in filt:
            op = str(filt.get("operator") or filt.get("op") or "eq").strip().lower()
            if op == "in":
                values = _as_code_list(filt.get("value"))
            elif op == "eq":
                values = _as_code_list({"operator": "eq", "value": filt.get("value")})
            else:
                raise ValueError(f"Operador no soportado: {op}")
        else:
            raise ValueError("filter.field requiere values o value")
        placeholders = []
        params = {}
        for i, val in enumerate(values):
            key = f"tf_v_{i}"
            params[key] = val
            placeholders.append(f"%({key})s")
        if len(placeholders) == 1:
            sql = f"TRIM(BOTH FROM {col}::text) = {placeholders[0]}"
        else:
            sql = f"TRIM(BOTH FROM {col}::text) IN ({', '.join(placeholders)})"
        return sql, params

    raise ValueError("filter no reconocido (use codigo_act o field+values)")


def materialize_where_for_view(
    where_sql: Optional[str],
    params: Optional[Dict[str, Any]],
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Incrusta literales seguros en el WHERE (CREATE VIEW no admite binds tipados).

    Los valores ya pasaron por ``_as_code_list`` (alfanuméricos cortos).
    """
    sql_txt = (where_sql or "").strip()
    if not sql_txt:
        return None, {}
    binds = dict(params or {})
    if not binds:
        return sql_txt, {}
    out = sql_txt
    for key, val in binds.items():
        placeholder = f"%({key})s"
        if placeholder not in out:
            continue
        s = str(val)
        if not re.match(r"^[0-9A-Za-z_\-]{1,32}$", s):
            raise ValueError(f"Valor de filtro no materializable: {s!r}")
        out = out.replace(placeholder, f"'{s}'")
    if "%(" in out:
        raise ValueError("Parámetros de filtro sin materializar en WHERE de vista")
    return out, {}


def publication_ids_from_layer(
    layer_id: str,
    entry: Dict[str, Any],
) -> Dict[str, Any]:
    """Resuelve estrategia + ids de publicación para una capa del catálogo."""
    lid = (layer_id or "").strip().lower()
    data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
    source_table = str(data.get("table") or data.get("gid_table") or "").strip().lower()
    pub = entry.get("publication") if isinstance(entry.get("publication"), dict) else {}
    strategy = normalize_tile_strategy(pub.get("tile_strategy"))
    published_id = str(pub.get("published_id") or "").strip().lower()
    if strategy == "filtered":
        published_id = published_id or lid
    else:
        published_id = published_id or source_table
    filt = data.get("filter") if isinstance(data.get("filter"), dict) else None
    return {
        "layer_id": lid,
        "source_table": source_table,
        "tile_strategy": strategy,
        "published_id": published_id,
        "filter": filt,
    }
