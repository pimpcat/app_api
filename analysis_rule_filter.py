"""Filtros por reglas para «elementos de análisis» (DENUE / CLUES).

Estructura::

    {"groups": [{"rules": [{"field": "codigo_act", "op": "starts_with", "values": ["6111"]}]}]}

Reglas de un grupo se combinan con AND; grupos entre sí con OR.
Columnas validadas contra la tabla; valores siempre por bind (psycopg ``%(name)s``).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Tuple

from utils import quote_ident

MAX_GROUPS = 10
MAX_RULES_PER_GROUP = 20
MAX_VALUES_PER_RULE = 1000
MAX_VALUE_LEN = 120

LIST_OPS = ("in", "not_in", "starts_with", "contains")
NUMERIC_OPS = ("gt", "gte", "lt", "lte", "between")
EMPTY_OPS = ("empty", "not_empty")
OPS = LIST_OPS + NUMERIC_OPS + EMPTY_OPS

OP_LABELS = {
    "in": "es alguno de",
    "not_in": "no es ninguno de",
    "starts_with": "empieza con",
    "contains": "contiene",
    "gt": "mayor que",
    "gte": "mayor o igual que",
    "lt": "menor que",
    "lte": "menor o igual que",
    "between": "entre",
    "empty": "está vacío",
    "not_empty": "no está vacío",
}

_SQL_CMP = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_DIGIT_COLUMNS = frozenset({"codigo_act"})


def _clean_values(raw: Any) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raw = [raw]
    out: List[str] = []
    seen = set()
    for v in raw:
        text = str(v if v is not None else "").strip()[:MAX_VALUE_LEN]
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _to_number(text: str) -> float:
    try:
        return float(str(text).replace(",", ""))
    except ValueError as exc:
        raise ValueError(f"RULE_VALUE_NOT_NUMERIC:{text}") from exc


def validate_rule_filter(filt: Any, columns: Mapping[str, Any]) -> Dict[str, Any]:
    """Normaliza y valida; ``columns`` = nombres de columna válidos (dict o set)."""
    if not isinstance(filt, dict):
        raise ValueError("FILTER_INVALID")
    groups = filt.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("FILTER_EMPTY")
    if len(groups) > MAX_GROUPS:
        raise ValueError("FILTER_TOO_MANY_GROUPS")
    clean_groups: List[Dict[str, Any]] = []
    for gi, group in enumerate(groups, start=1):
        rules = group.get("rules") if isinstance(group, dict) else None
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"FILTER_GROUP_EMPTY:{gi}")
        if len(rules) > MAX_RULES_PER_GROUP:
            raise ValueError(f"FILTER_TOO_MANY_RULES:{gi}")
        clean_rules: List[Dict[str, Any]] = []
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError("RULE_INVALID")
            field = str(rule.get("field") or "").strip().lower()
            if not _IDENT_RE.match(field) or field not in columns:
                raise ValueError(f"COLUMN_NOT_FOUND:{field or '?'}")
            op = str(rule.get("op") or "").strip().lower()
            if op not in OPS:
                raise ValueError(f"RULE_OP_INVALID:{op or '?'}")
            values = _clean_values(rule.get("values"))
            if op in EMPTY_OPS:
                values = []
            elif op in LIST_OPS:
                if not values:
                    raise ValueError(f"RULE_VALUES_EMPTY:{field}")
                if len(values) > MAX_VALUES_PER_RULE:
                    raise ValueError(f"RULE_TOO_MANY_VALUES:{field}")
            elif op == "between":
                if len(values) != 2:
                    raise ValueError(f"RULE_BETWEEN_TWO_VALUES:{field}")
                nums = sorted((_to_number(v) for v in values))
                values = [_fmt_num(n) for n in nums]
            else:
                if len(values) != 1:
                    raise ValueError(f"RULE_ONE_VALUE:{field}")
                values = [_fmt_num(_to_number(values[0]))]
            clean_rules.append({"field": field, "op": op, "values": values})
        clean_groups.append({"rules": clean_rules})
    return {"groups": clean_groups}


def _fmt_num(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else repr(float(n))


def _text_expr(alias: str, field: str) -> str:
    col = f"{alias}.{quote_ident(field)}"
    if field in _DIGIT_COLUMNS:
        return f"regexp_replace(TRIM({col}::text), '[^0-9]', '', 'g')"
    return f"TRIM({col}::text)"


def _num_expr(alias: str, field: str) -> str:
    txt = f"TRIM({alias}.{quote_ident(field)}::text)"
    return f"(CASE WHEN {txt} ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN {txt}::numeric END)"


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _norm_list_value(field: str, value: str) -> str:
    if field in _DIGIT_COLUMNS:
        return re.sub(r"[^0-9]", "", value)
    return value


def _rule_sql(rule: Mapping[str, Any], alias: str, key: str) -> Tuple[str, Dict[str, Any]]:
    field = rule["field"]
    op = rule["op"]
    values = [str(v) for v in rule.get("values") or []]
    col = f"{alias}.{quote_ident(field)}"
    if op == "empty":
        return f"({col} IS NULL OR TRIM({col}::text) = '')", {}
    if op == "not_empty":
        return f"({col} IS NOT NULL AND TRIM({col}::text) <> '')", {}
    if op in ("in", "not_in"):
        vals = [v for v in (_norm_list_value(field, x) for x in values) if v]
        expr = _text_expr(alias, field)
        if op == "in":
            return f"({expr} = ANY(%({key})s))", {key: vals}
        return f"({col} IS NULL OR NOT ({expr} = ANY(%({key})s)))", {key: vals}
    if op in ("starts_with", "contains"):
        expr = _text_expr(alias, field)
        pats = []
        for v in values:
            v = _norm_list_value(field, v)
            if not v:
                continue
            esc = _like_escape(v)
            pats.append(f"{esc}%" if op == "starts_with" else f"%{esc}%")
        like = "LIKE" if op == "starts_with" else "ILIKE"
        return f"({expr} {like} ANY(%({key})s))", {key: pats}
    num = _num_expr(alias, field)
    if op == "between":
        return (
            f"({num} BETWEEN %({key}_a)s AND %({key}_b)s)",
            {f"{key}_a": float(values[0]), f"{key}_b": float(values[1])},
        )
    return f"({num} {_SQL_CMP[op]} %({key})s)", {key: float(values[0])}


def rule_filter_where_sql(
    filt: Mapping[str, Any], *, alias: str, param_prefix: str = "rf"
) -> Tuple[str, Dict[str, Any]]:
    """Cláusula WHERE parametrizada; ``("", {})`` si el filtro está vacío."""
    prefix = re.sub(r"[^a-zA-Z0-9_]", "_", param_prefix or "rf") or "rf"
    params: Dict[str, Any] = {}
    group_sql: List[str] = []
    for gi, group in enumerate((filt or {}).get("groups") or []):
        parts: List[str] = []
        for ri, rule in enumerate((group or {}).get("rules") or []):
            if not isinstance(rule, Mapping) or not _IDENT_RE.match(str(rule.get("field") or "")):
                continue
            if rule.get("op") not in OPS:
                continue
            sql, p = _rule_sql(rule, alias, f"{prefix}_{gi}_{ri}")
            parts.append(sql)
            params.update(p)
        if parts:
            group_sql.append("(" + " AND ".join(parts) + ")")
    if not group_sql:
        return "", {}
    return "(" + " OR ".join(group_sql) + ")", params


def describe_rule_filter(filt: Mapping[str, Any]) -> str:
    """Texto legible (para el Studio y la descripción por defecto)."""
    out: List[str] = []
    for group in (filt or {}).get("groups") or []:
        parts = []
        for rule in (group or {}).get("rules") or []:
            vals = rule.get("values") or []
            label = OP_LABELS.get(rule.get("op"), rule.get("op"))
            if rule.get("op") in EMPTY_OPS:
                parts.append(f"{rule.get('field')} {label}")
            elif rule.get("op") == "between":
                parts.append(f"{rule.get('field')} {label} {vals[0]} y {vals[1]}")
            else:
                preview = ", ".join(vals[:5]) + ("…" if len(vals) > 5 else "")
                parts.append(f"{rule.get('field')} {label} {preview}")
        if parts:
            out.append(" y ".join(parts))
    return " — o — ".join(out)
