"""Importación de shapefile (.shp o .zip) a PostGIS para Visor Studio."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from config import get_settings
from database import get_geo_db


def _slug_table(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")
    if not base:
        raise ValueError("INVALID_TABLE_NAME")
    if not base.startswith("c_"):
        base = f"c_{base}"
    return base[:63]


def _pg_connection_for_ogr(*, database_url: Optional[str] = None) -> Tuple[str, Dict[str, str]]:
    """
    Cadena PG: para ogr2ogr + env con PGPASSWORD.

    No pone la contraseña en la cadena (evita fallos con * % @ espacios).
    Deshace percent-encoding del DSN AMIGO (%2A → *).
    """
    settings = get_settings()
    url = (database_url or settings.get("database_url") or "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL missing")
    parsed = urlparse(url.replace("postgresql://", "postgres://", 1))
    host = parsed.hostname or "db_mapas"
    port = parsed.port or 5432
    user = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    default_db = (
        settings.get("database_name")
        if not database_url
        else None
    ) or "atlas"
    dbname = unquote((parsed.path or "").lstrip("/") or "") or default_db
    parts = [f"host={host}", f"port={port}", f"dbname={dbname}"]
    if user:
        parts.append(f"user={user}")
    env = os.environ.copy()
    if password:
        env["PGPASSWORD"] = password
    return "PG:" + " ".join(parts), env


def _pg_connection_string(*, database_url: Optional[str] = None) -> str:
    """Compat tests / callers que solo quieren la cadena (sin password en claro)."""
    conn, _env = _pg_connection_for_ogr(database_url=database_url)
    return conn



def _safe_zip_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extrae ZIP rechazando rutas con .. (zip slip)."""
    dest_root = dest.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    for member in zf.namelist():
        if not member or member.endswith("/"):
            continue
        target = (dest_root / member).resolve()
        try:
            target.relative_to(dest_root)
        except ValueError as exc:
            raise ValueError("ZIP_PATH_TRAVERSAL") from exc
    zf.extractall(dest_root)


def _extract_shp_dir(archive_path: Path) -> Path:
    if archive_path.suffix.lower() == ".zip":
        dest = archive_path.parent / "shp_extract"
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        with zipfile.ZipFile(archive_path, "r") as zf:
            _safe_zip_extract(zf, dest)
        shp_files = list(dest.rglob("*.shp"))
        if not shp_files:
            raise ValueError("ZIP_WITHOUT_SHP")
        return shp_files[0].parent
    if archive_path.suffix.lower() == ".shp":
        return archive_path.parent
    raise ValueError("UNSUPPORTED_FORMAT")


def _find_shp_file(folder: Path) -> Path:
    shp_files = sorted(folder.glob("*.shp"))
    if not shp_files:
        shp_files = sorted(folder.rglob("*.shp"))
    if not shp_files:
        raise ValueError("SHP_NOT_FOUND")
    return shp_files[0]


def _list_shp_files(folder: Path) -> List[Path]:
    shp_files = sorted(folder.rglob("*.shp"))
    if not shp_files:
        raise ValueError("SHP_NOT_FOUND")
    return shp_files


def _sidecar_status(shp_path: Path) -> tuple[bool, List[str]]:
    missing: List[str] = []
    base = shp_path.with_suffix("")
    for ext in (".dbf", ".shx"):
        if not Path(f"{base}{ext}").is_file():
            missing.append(ext)
    return (len(missing) == 0, missing)


def _candidate_id(source_file: str, shp_relpath: str) -> str:
    rel = (shp_relpath or "").replace("\\", "/").lstrip("/")
    return f"{source_file}::{rel}"


def _dedupe_suggested_tables(items: List[Dict[str, Any]]) -> None:
    seen: set[str] = set()
    for item in items:
        base = str(item.get("suggested_table") or "").strip()
        if not base:
            continue
        name = base
        n = 2
        while name.lower() in seen:
            suffix = f"_{n}"
            name = f"{base[: 63 - len(suffix)]}{suffix}"
            n += 1
        item["suggested_table"] = name
        seen.add(name.lower())


_SHAPE_UPLOAD_SUFFIXES = (".shp", ".dbf", ".shx", ".prj", ".cpg", ".sbn", ".sbx")
_TARGET_STORE_SRID = 3857

# Charset del DBF (INEGI/DENUE suele ser Windows-1252; PostGIS recibe UTF-8 vía ogr).
_ENCODING_ALIASES = {
    "UTF8": "UTF-8",
    "UTF-8": "UTF-8",
    "CP1252": "CP1252",
    "WINDOWS-1252": "CP1252",
    "WINDOWS1252": "CP1252",
    "1252": "CP1252",
    "ANSI": "CP1252",
    "SYSTEM": "CP1252",
    "ISO-8859-1": "ISO-8859-1",
    "ISO8859-1": "ISO-8859-1",
    "LATIN1": "ISO-8859-1",
    "LATIN-1": "ISO-8859-1",
}
_ENCODING_CANDIDATES = ("UTF-8", "CP1252", "ISO-8859-1")
_DEFAULT_DBF_ENCODING = "CP1252"
_SPANISH_CHARS = frozenset("áéíóúüñÁÉÍÓÚÜÑ¿¡°")


def normalize_dbf_encoding(value: Optional[str]) -> Optional[str]:
    """Normaliza alias de charset; None/auto → None (resolver automático)."""
    raw = (value or "").strip()
    if not raw or raw.lower() in ("auto", "detect", "default"):
        return None
    key = raw.upper().replace("_", "-").replace(" ", "")
    # Re-insert hyphen for ISO-8859-1 style after strip spaces
    if key.startswith("ISO8859"):
        key = "ISO-8859-" + key[7:].lstrip("-")
    if key in ("WINDOWS1252", "WINDOWS-1252", "CP1252", "1252", "ANSI", "SYSTEM"):
        return "CP1252"
    if key in ("UTF8", "UTF-8"):
        return "UTF-8"
    if key in ("ISO-8859-1", "LATIN1", "LATIN-1"):
        return "ISO-8859-1"
    return _ENCODING_ALIASES.get(raw.upper().replace(" ", "-"), raw.upper())


def _read_cpg_encoding(shp_path: Path) -> Optional[str]:
    cpg = shp_path.with_suffix(".cpg")
    if not cpg.is_file():
        return None
    try:
        text = cpg.read_text(encoding="ascii", errors="ignore").strip().splitlines()
        if not text:
            return None
        return normalize_dbf_encoding(text[0]) or text[0].strip().upper()
    except OSError:
        return None


def _sample_dbf_bytes(shp_path: Path, *, max_bytes: int = 65536) -> bytes:
    dbf = shp_path.with_suffix(".dbf")
    if not dbf.is_file():
        return b""
    try:
        raw = dbf.read_bytes()
    except OSError:
        return b""
    if len(raw) <= 32:
        return raw
    # Offset real del primer registro (byte 8-9 little-endian).
    header_len = int.from_bytes(raw[8:10], "little")
    if header_len < 32 or header_len >= len(raw):
        header_len = 32
    return raw[header_len : header_len + max_bytes]


def _score_dbf_encoding(sample: bytes, encoding: str) -> int:
    """Puntúa un charset: premia acentos españoles y penaliza U+FFFD / fallos."""
    if not sample:
        return 0
    try:
        text = sample.decode(encoding, errors="strict")
        strict_ok = True
    except UnicodeDecodeError:
        text = sample.decode(encoding, errors="replace")
        strict_ok = False
    replacements = text.count("\ufffd")
    spanish = sum(1 for ch in text if ch in _SPANISH_CHARS)
    high = sum(1 for ch in text if ord(ch) >= 128 and ch != "\ufffd")
    score = spanish * 25 + high - replacements * 80
    if not strict_ok:
        score -= 40
    if encoding == "UTF-8" and not strict_ok:
        score -= 200
    return score


def _utf8_sample_is_genuine(sample: bytes) -> bool:
    """True solo si el DBF es UTF-8 real (secuencias multibyte + acentos), no ASCII vacío."""
    if not sample:
        return False
    try:
        text = sample.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return False
    # Acentos latinos en UTF-8 suelen ser C3 xx (ñ, á, …).
    if not re.search(rb"[\xC2-\xDF][\x80-\xBF]", sample):
        return False
    return sum(1 for ch in text if ch in _SPANISH_CHARS) > 0


def resolve_shape_encoding(
    shp_path: Path,
    *,
    override: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resuelve charset del DBF para ogr2ogr (SHAPE_ENCODING).

    Política Atlas MX: preferir Windows-1252 (INEGI/DENUE). Solo UTF-8 si el
    cuerpo del DBF es UTF-8 genuino. Un .cpg «UTF-8» mentiroso no manda.
    """
    forced = normalize_dbf_encoding(override)
    cpg = _read_cpg_encoding(shp_path)
    sample = _sample_dbf_bytes(shp_path)
    scores = {enc: _score_dbf_encoding(sample, enc) for enc in _ENCODING_CANDIDATES}
    utf8_ok = _utf8_sample_is_genuine(sample)

    if forced:
        return {
            "encoding": forced,
            "source": "override",
            "cpg": cpg,
            "scores": scores,
            "warning": None,
            "note": f"Forzado: {forced}",
        }

    if utf8_ok and scores.get("UTF-8", -10**9) >= scores.get("CP1252", -10**9):
        return {
            "encoding": "UTF-8",
            "source": "heuristic",
            "cpg": cpg,
            "scores": scores,
            "warning": None,
            "note": "UTF-8 (DBF con acentos válidos)",
        }

    warning = None
    if cpg == "UTF-8" and not utf8_ok:
        warning = (
            "El .cpg indica UTF-8, pero el DBF no es UTF-8 válido (típico INEGI). "
            "Se usa Windows-1252."
        )
    elif cpg and cpg not in ("CP1252", "ISO-8859-1") and not utf8_ok:
        warning = f"Se ignora .cpg={cpg}; se usa Windows-1252 (Atlas MX)."

    # .cpg CP1252 / Latin-1 coherente
    if cpg in ("CP1252", "ISO-8859-1"):
        return {
            "encoding": cpg,
            "source": "cpg",
            "cpg": cpg,
            "scores": scores,
            "warning": None,
            "note": f"{cpg} (.cpg)",
        }

    return {
        "encoding": _DEFAULT_DBF_ENCODING,
        "source": "default" if not warning else "heuristic",
        "cpg": cpg,
        "scores": scores,
        "warning": warning or (
            None if cpg else "Sin .cpg; se usa Windows-1252 (típico INEGI)."
        ),
        "note": f"{_DEFAULT_DBF_ENCODING} (default MX)",
    }


_FFFD_UTF8 = b"\xef\xbf\xbd"
# «ñ» → «Ã±», «Ñ» → «Ã‘», «á» → «Ã¡»: UTF-8 leído como Windows-1252 y vuelto a guardar en UTF-8.
_DOUBLE_UTF8_RE = re.compile(rb"\xc3[\x82\x83](?:\xc2[\x80-\xbf]|\xe2\x80[\x98-\x9e])")
_DOUBLE_TEXT_PATTERN = "\u00c3[\u0080-\u00bf\u2018-\u201e]"


def inspect_dbf_damage(shp_path: Path) -> Dict[str, Any]:
    """Detecta si el DBF **ya trae** caracteres perdidos (U+FFFD) o doble codificación.

    Ningún charset lo repara: el archivo viene de una exportación mala, no del original.
    """
    dbf = shp_path.with_suffix(".dbf")
    try:
        raw = dbf.read_bytes() if dbf.is_file() else b""
    except OSError:
        raw = b""
    header_len = int.from_bytes(raw[8:10], "little") if len(raw) > 32 else 0
    body = raw[header_len:] if 32 <= header_len < len(raw) else raw
    replacement = body.count(_FFFD_UTF8)
    double = len(_DOUBLE_UTF8_RE.findall(body))
    message = None
    if replacement:
        message = (
            f"El archivo ya contiene {replacement} carácter(es) perdido(s) (�). "
            "No se puede reparar al importar: use el shapefile original (p. ej. INEGI)."
        )
    elif double:
        message = (
            f"El archivo parece doblemente codificado ({double} casos tipo «Ã±»). "
            "Use el shapefile original."
        )
    return {
        "replacement_chars": replacement,
        "double_encoded": double,
        "damaged": bool(replacement or double),
        "message": message,
    }


def table_text_quality(schema: str, table: str, *, sample_columns: int = 5) -> Dict[str, Any]:
    """Cuenta registros con U+FFFD o doble codificación en columnas de texto de una tabla."""
    from utils import quote_ident

    with get_geo_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
               AND data_type IN ('character varying', 'text', 'character')
             ORDER BY ordinal_position
            """,
            (schema, table),
        )
        cols = [str(r["column_name"]) for r in cur.fetchall() or []]
        if not cols:
            return {"text_columns": 0, "total": 0, "rows_replacement": 0, "rows_double": 0,
                    "columns": [], "ok": True, "message": None}
        concat = "concat_ws(' ', " + ", ".join(f"t.{quote_ident(c)}" for c in cols) + ")"
        per_col = ", ".join(
            f"count(*) FILTER (WHERE strpos(t.{quote_ident(c)}::text, chr(65533)) > 0) AS c{i}"
            for i, c in enumerate(cols)
        )
        cur.execute("SET LOCAL statement_timeout = '60s'")
        cur.execute(
            f"""
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE strpos({concat}, chr(65533)) > 0) AS rows_replacement,
                   count(*) FILTER (WHERE {concat} ~ %(dbl)s) AS rows_double,
                   {per_col}
              FROM {quote_ident(schema)}.{quote_ident(table)} t
            """,
            {"dbl": _DOUBLE_TEXT_PATTERN},
        )
        row = cur.fetchone() or {}
    affected = sorted(
        ({"column": c, "rows": int(row.get(f"c{i}") or 0)} for i, c in enumerate(cols)),
        key=lambda x: -x["rows"],
    )
    affected = [a for a in affected if a["rows"]][:sample_columns]
    rep = int(row.get("rows_replacement") or 0)
    dbl = int(row.get("rows_double") or 0)
    message = None
    if rep:
        cols_txt = ", ".join(f"{a['column']} ({a['rows']})" for a in affected)
        message = f"{rep} registro(s) con caracteres perdidos (�) en: {cols_txt}."
    elif dbl:
        message = f"{dbl} registro(s) con texto doblemente codificado (tipo «Ã±»)."
    return {
        "text_columns": len(cols),
        "total": int(row.get("total") or 0),
        "rows_replacement": rep,
        "rows_double": dbl,
        "columns": affected,
        "ok": not (rep or dbl),
        "message": message,
    }


def ogr_encoding_setup(
    shp_path: Path, dbf_encoding: Optional[str] = None
) -> Tuple[Dict[str, Any], Dict[str, str], List[str]]:
    """(metadatos, variables de entorno, opciones -oo) para leer el DBF con el charset correcto."""
    enc_meta = resolve_shape_encoding(shp_path, override=dbf_encoding)
    enc = str(enc_meta["encoding"])
    # GDAL prioriza .cpg; reescribirlo evita UTF-8 mentiroso de INEGI.
    _write_shape_cpg(shp_path, enc)
    return enc_meta, {"SHAPE_ENCODING": enc}, ["-oo", f"ENCODING={enc}"]


def _write_shape_cpg(shp_path: Path, encoding: str) -> None:
    """Sobrescribe .cpg para que GDAL no ignore SHAPE_ENCODING por un CPG mentiroso."""
    cpg = shp_path.with_suffix(".cpg")
    label = {
        "CP1252": "CP1252",
        "UTF-8": "UTF-8",
        "ISO-8859-1": "ISO-8859-1",
    }.get(encoding, encoding)
    try:
        cpg.write_text(f"{label}\n", encoding="ascii")
    except OSError:
        pass


def _epsg_from_prj(shp_path: Path) -> Optional[int]:
    prj = shp_path.with_suffix(".prj")
    if not prj.is_file():
        return None
    try:
        text = prj.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    matches = re.findall(r'AUTHORITY\s*\[\s*"EPSG"\s*,\s*"(\d+)"\s*\]', text, flags=re.I)
    if not matches:
        return None
    try:
        return int(matches[-1])
    except ValueError:
        return None


def _geometry_family_from_ogr(name: str) -> str:
    g = (name or "").strip().lower()
    if "line" in g:
        return "line"
    if "polygon" in g or "curve" in g:
        return "polygon"
    return "point"


def _ogr_shape_preview(shp_path: Path) -> Dict[str, Any]:
    """Metadatos del shape antes de importar (conteo, geometría, SRID origen)."""
    preview: Dict[str, Any] = {
        "feature_count": None,
        "geometry_type": None,
        "geometry": None,
        "source_srid": None,
        "source_srid_label": None,
        "stored_srid": _TARGET_STORE_SRID,
        "reprojects_to_3857": True,
    }
    source_srid = _epsg_from_prj(shp_path)
    preview["source_srid"] = source_srid
    if source_srid:
        preview["source_srid_label"] = f"EPSG:{source_srid}"
    try:
        proc = subprocess.run(
            ["ogrinfo", "-al", "-so", str(shp_path)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout
            fc = re.search(r"Feature Count:\s*(\d+)", text, flags=re.I)
            if fc:
                preview["feature_count"] = int(fc.group(1))
            gt = re.search(r"Geometry:\s*([A-Za-z ]+)", text, flags=re.I)
            if gt:
                fam = _geometry_family_from_ogr(gt.group(1))
                preview["geometry_type"] = gt.group(1).strip()
                preview["geometry"] = fam
    except Exception:
        pass
    return preview


def _enrich_discover_item(item: Dict[str, Any], shp_path: Path) -> None:
    preview = _ogr_shape_preview(shp_path)
    item.update(preview)
    if item.get("source_srid") == _TARGET_STORE_SRID:
        item["srid_note"] = "EPSG:3857"
    elif item.get("source_srid"):
        item["srid_note"] = f"{item['source_srid_label']} → 3857"
    else:
        item["srid_note"] = "→ EPSG:3857"
    enc = resolve_shape_encoding(shp_path)
    item["dbf_encoding"] = enc["encoding"]
    item["dbf_encoding_source"] = enc["source"]
    item["dbf_encoding_note"] = enc.get("note")
    item["dbf_encoding_warning"] = enc.get("warning")
    item["dbf_encoding_cpg"] = enc.get("cpg")
    damage = inspect_dbf_damage(shp_path)
    item["dbf_damage"] = damage
    if damage["damaged"]:
        item["dbf_encoding_warning"] = damage["message"]


def _safe_text_quality(schema: str, table: str) -> Optional[Dict[str, Any]]:
    try:
        return table_text_quality(schema, table)
    except Exception:
        return None


def build_shp_import_summary(rows: List[Dict[str, Any]], *, waited_ms: int = 0) -> Dict[str, Any]:
    """Resumen agregado para UI tras import batch."""
    ok_rows = [r for r in rows if r.get("ok")]
    by_geometry: Dict[str, int] = {}
    total_features = 0
    in_martin = 0
    pending_martin = 0
    for row in ok_rows:
        geom = str(row.get("geometry") or "point").lower()
        by_geometry[geom] = by_geometry.get(geom, 0) + 1
        total_features += int(row.get("feature_count") or 0)
        if row.get("in_martin"):
            in_martin += 1
        elif row.get("pending_martin") or row.get("needs_martin_reload"):
            pending_martin += 1
    return {
        "imported": len(ok_rows),
        "failed": len(rows) - len(ok_rows),
        "total": len(rows),
        "total_features": total_features,
        "by_geometry": by_geometry,
        "in_martin": in_martin,
        "pending_martin": pending_martin,
        "waited_ms": waited_ms,
    }


def _stage_upload_files(staging: Path, uploads: List[Tuple[bytes, str]]) -> None:
    """Materializa uploads en staging/files (sueltos) y staging/zips/<zip> (extraídos)."""
    files_dir = staging / "files"
    zips_dir = staging / "zips"
    files_dir.mkdir(parents=True, exist_ok=True)
    zips_dir.mkdir(parents=True, exist_ok=True)
    for content, filename in uploads:
        safe = Path(filename or "upload").name
        suffix = Path(safe).suffix.lower()
        if suffix == ".zip":
            archive = files_dir / safe
            archive.write_bytes(content)
            dest = zips_dir / safe
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True)
            with zipfile.ZipFile(archive, "r") as zf:
                _safe_zip_extract(zf, dest)
        elif suffix in _SHAPE_UPLOAD_SUFFIXES:
            (files_dir / safe).write_bytes(content)
        elif suffix:
            raise ValueError("UNSUPPORTED_FORMAT")


def _resolve_staged_shp(staging: Path, source_file: str, shp_relpath: str) -> Path:
    sf = Path(source_file or "").name
    rel = (shp_relpath or sf).replace("\\", "/").lstrip("/")
    if sf.lower().endswith(".shp"):
        shp_path = (staging / "files" / sf).resolve()
        if not shp_path.is_file():
            raise ValueError("SHP_NOT_FOUND")
        return shp_path
    extract_root = (staging / "zips" / sf).resolve()
    shp_path = (extract_root / rel).resolve()
    try:
        shp_path.relative_to(extract_root)
    except ValueError as exc:
        raise ValueError("SHP_NOT_FOUND") from exc
    if not shp_path.is_file():
        raise ValueError("SHP_NOT_FOUND")
    return shp_path


def _discover_in_staging(staging: Path) -> List[Dict[str, Any]]:
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"
    items: List[Dict[str, Any]] = []

    files_dir = staging / "files"
    if files_dir.is_dir():
        for shp_path in sorted(files_dir.glob("*.shp")):
            source_file = shp_path.name
            sidecars_ok, missing = _sidecar_status(shp_path)
            suggested = _slug_table(shp_path.stem)
            items.append(
                {
                    "id": _candidate_id(source_file, source_file),
                    "source_file": source_file,
                    "shp_path": source_file,
                    "shp_stem": shp_path.stem,
                    "suggested_table": suggested,
                    "sidecars_ok": sidecars_ok,
                    "missing_sidecars": missing,
                    "table_exists": _table_exists(schema, suggested),
                }
            )
            _enrich_discover_item(items[-1], shp_path)

    zips_dir = staging / "zips"
    if zips_dir.is_dir():
        for extract_root in sorted(p for p in zips_dir.iterdir() if p.is_dir()):
            source_file = extract_root.name
            for shp_path in _list_shp_files(extract_root):
                rel = shp_path.relative_to(extract_root).as_posix()
                sidecars_ok, missing = _sidecar_status(shp_path)
                suggested = _slug_table(shp_path.stem)
                items.append(
                    {
                        "id": _candidate_id(source_file, rel),
                        "source_file": source_file,
                        "shp_path": rel,
                        "shp_stem": shp_path.stem,
                        "suggested_table": suggested,
                        "sidecars_ok": sidecars_ok,
                        "missing_sidecars": missing,
                        "table_exists": _table_exists(schema, suggested),
                    }
                )
                _enrich_discover_item(items[-1], shp_path)

    if not items:
        raise ValueError("SHP_NOT_FOUND")
    return items


def discover_shapefiles(content: bytes, filename: str) -> List[Dict[str, Any]]:
    """Lista shapes detectados en un .shp suelto o .zip (sin importar a PostGIS)."""
    return discover_uploads([(content, filename)])


def discover_uploads(uploads: List[Tuple[bytes, str]]) -> List[Dict[str, Any]]:
    """Descubre shapes en varios archivos (.shp / sidecars / .zip)."""
    if not uploads:
        raise ValueError("EMPTY_FILE")
    with tempfile.TemporaryDirectory(prefix="visor_shp_disc_") as tmp:
        staging = Path(tmp)
        _stage_upload_files(staging, uploads)
        items = _discover_in_staging(staging)
    _dedupe_suggested_tables(items)
    return items


def _geo_dsn_for_ogr() -> Optional[str]:
    """DSN de la instancia activa (JWT / cve_ent); si no hay, GEO_DATABASE_URL del nodo."""
    try:
        from amigo.instance_geo import dsn_for_current_instance

        inst = dsn_for_current_instance()
        if inst:
            return inst
    except Exception:
        pass
    settings = get_settings()
    return (settings.get("geo_database_url") or "").strip() or None


def import_shapefile_target(
    content: bytes,
    filename: str,
    *,
    shp_relpath: str,
    table_name: str,
    companion_uploads: Optional[List[Tuple[bytes, str]]] = None,
    dbf_encoding: Optional[str] = None,
) -> Dict[str, Any]:
    """Importa un shape concreto (archivo suelto o ruta dentro de ZIP)."""
    if not content:
        raise ValueError("EMPTY_FILE")
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"
    geo_url = _geo_dsn_for_ogr()
    safe_name = _slug_table(table_name)
    if _table_exists(schema, safe_name):
        raise ValueError(f"TABLE_EXISTS:{safe_name}")

    safe_filename = Path(filename or "upload").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".shp", ".zip"):
        raise ValueError("UNSUPPORTED_FORMAT")

    uploads: List[Tuple[bytes, str]] = [(content, safe_filename)]
    if companion_uploads:
        uploads.extend(companion_uploads)

    with tempfile.TemporaryDirectory(prefix="visor_shp_") as tmp:
        staging = Path(tmp)
        _stage_upload_files(staging, uploads)
        shp_path = _resolve_staged_shp(staging, safe_filename, shp_relpath or safe_filename)

        sidecars_ok, missing = _sidecar_status(shp_path)
        if not sidecars_ok:
            raise ValueError(f"MISSING_SIDECARS:{','.join(missing)}")

        enc_meta = _ogr2ogr_import(
            shp_path,
            safe_name,
            schema,
            database_url=geo_url,
            dbf_encoding=dbf_encoding,
        ) or {}

    geometry = _geometry_type(schema, safe_name)
    columns = _list_columns(schema, safe_name)
    count = _feature_count(schema, safe_name)
    rel = shp_relpath or safe_filename
    return {
        "table": safe_name,
        "geometry": geometry,
        "columns": columns,
        "feature_count": count,
        "source_file": safe_filename,
        "shp_path": rel,
        "shp_stem": Path(rel).stem,
        "dbf_encoding": enc_meta.get("encoding"),
        "dbf_encoding_source": enc_meta.get("source"),
        "dbf_encoding_warning": enc_meta.get("warning"),
        "dbf_damage": enc_meta.get("source_damage"),
        "text_quality": _safe_text_quality(schema, safe_name),
    }


def import_shapefile_batch(
    uploads_by_name: Dict[str, Tuple[bytes, str]],
    assignments: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Importa varios shapes secuencialmente.
    assignments: [{ id?, source_file, shp_path, table_name }]
    """
    if not assignments:
        raise ValueError("EMPTY_BATCH")

    seen_tables: set[str] = set()
    results: List[Dict[str, Any]] = []
    ok_count = 0
    error_count = 0
    all_uploads = list(uploads_by_name.values())

    with tempfile.TemporaryDirectory(prefix="visor_shp_batch_") as tmp:
        staging = Path(tmp)
        _stage_upload_files(staging, all_uploads)

        for idx, item in enumerate(assignments):
            source_file = str(item.get("source_file") or "").strip()
            shp_path = str(item.get("shp_path") or "").strip()
            table_name = str(item.get("table_name") or "").strip()
            item_id = str(item.get("id") or _candidate_id(source_file, shp_path))

            row: Dict[str, Any] = {
                "id": item_id,
                "source_file": source_file,
                "shp_path": shp_path,
                "table_name": table_name,
                "ok": False,
                "index": idx,
            }

            if not source_file or not table_name:
                row["error"] = "MISSING_FIELDS"
                row["message"] = "Faltan source_file o table_name"
                error_count += 1
                results.append(row)
                continue

            if source_file not in uploads_by_name:
                row["error"] = "SOURCE_NOT_FOUND"
                row["message"] = f"No se encontró el archivo «{source_file}» en la carga"
                error_count += 1
                results.append(row)
                continue

            try:
                safe_table = _slug_table(table_name)
            except ValueError:
                row["error"] = "INVALID_TABLE_NAME"
                row["message"] = "Nombre de tabla inválido"
                error_count += 1
                results.append(row)
                continue

            if safe_table.lower() in seen_tables:
                row["error"] = "DUPLICATE_TABLE"
                row["message"] = f"Nombre de tabla duplicado en el lote: {safe_table}"
                error_count += 1
                results.append(row)
                continue
            seen_tables.add(safe_table.lower())

            settings = get_settings()
            schema = settings.get("geo_schema") or "geo"
            geo_url = _geo_dsn_for_ogr()

            if _table_exists(schema, safe_table):
                row["error"] = "TABLE_EXISTS"
                row["message"] = f"TABLE_EXISTS:{safe_table}"
                error_count += 1
                results.append(row)
                continue

            try:
                shp_file = _resolve_staged_shp(staging, source_file, shp_path or source_file)
                sidecars_ok, missing = _sidecar_status(shp_file)
                if not sidecars_ok:
                    raise ValueError(f"MISSING_SIDECARS:{','.join(missing)}")
                enc_override = item.get("dbf_encoding") or item.get("encoding")
                enc_meta = _ogr2ogr_import(
                    shp_file,
                    safe_table,
                    schema,
                    database_url=geo_url,
                    dbf_encoding=enc_override if isinstance(enc_override, str) else None,
                ) or {}
                geometry = _geometry_type(schema, safe_table)
                columns = _list_columns(schema, safe_table)
                count = _feature_count(schema, safe_table)
                row.update(
                    {
                        "table": safe_table,
                        "geometry": geometry,
                        "columns": columns,
                        "feature_count": count,
                        "shp_stem": Path(shp_path or source_file).stem,
                        "ok": True,
                        "dbf_encoding": enc_meta.get("encoding"),
                        "dbf_encoding_source": enc_meta.get("source"),
                        "dbf_encoding_warning": enc_meta.get("warning"),
                        "dbf_damage": enc_meta.get("source_damage"),
                        "text_quality": _safe_text_quality(schema, safe_table),
                    }
                )
                ok_count += 1
            except ValueError as exc:
                raw = str(exc)
                row["error"] = raw.split(":", 1)[0] if ":" in raw else raw
                row["message"] = raw
                error_count += 1
            except RuntimeError as exc:
                row["error"] = "OGR2OGR"
                row["message"] = str(exc)[:500]
                error_count += 1

            results.append(row)

    return {
        "results": results,
        "ok_count": ok_count,
        "error_count": error_count,
        "total": len(assignments),
    }


def _ogr2ogr_import(
    shp_path: Path,
    table: str,
    schema: str,
    *,
    nlt: str = "PROMOTE_TO_MULTI",
    database_url: Optional[str] = None,
    dbf_encoding: Optional[str] = None,
) -> Dict[str, Any]:
    """Importa SHP a PostGIS.

    ``PRECISION=NO`` evita NUMERIC(width,scale) heredado del DBF (p. ej. latitud
    con scale 17 y un solo dígito entero → overflow con valores como 16.75).

    ``nlt``: p. ej. ``POINT`` (capas punto) o ``PROMOTE_TO_MULTI`` (línea/polígono).

    ``dbf_encoding``: charset del DBF (CP1252, UTF-8, …) o None/auto para detectar.
    Devuelve metadatos del encoding aplicado.
    """
    nlt_val = (nlt or "PROMOTE_TO_MULTI").strip().upper() or "PROMOTE_TO_MULTI"
    damage = inspect_dbf_damage(shp_path)
    enc_meta, enc_env, enc_oo = ogr_encoding_setup(shp_path, dbf_encoding)
    enc_meta = {**enc_meta, "source_damage": damage}
    conn, env = _pg_connection_for_ogr(database_url=database_url)
    env = dict(env)
    # GDAL Shapefile: convierte atributos al charset del proceso (UTF-8 en PG).
    env.update(enc_env)
    qualified = f"{schema}.{table}"
    cmd = [
        "ogr2ogr",
        "-overwrite",
        "-f",
        "PostgreSQL",
        conn,
        "-lco",
        f"SCHEMA={schema}",
        "-lco",
        "GEOMETRY_NAME=the_geom",
        "-lco",
        "FID=gid",
        "-lco",
        "PRECISION=NO",
        "-nlt",
        nlt_val,
        "-t_srs",
        "EPSG:3857",
        "-nln",
        qualified,
        *enc_oo,
        str(shp_path),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, timeout=300, env=env
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "ogr2ogr failed").strip()
        raise RuntimeError(f"OGR2OGR:{err[:500]}")
    return enc_meta


def _table_exists(schema: str, table: str) -> bool:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                 WHERE table_schema = %s AND table_name = %s
                """,
                (schema, table),
            )
            return cur.fetchone() is not None


def _geometry_type(schema: str, table: str) -> str:
    """Familia lógica: point | line | polygon (Multi* cuenta como la familia)."""
    detail = _geometry_type_detail(schema, table)
    if "line" in detail:
        return "line"
    if "polygon" in detail:
        return "polygon"
    return "point"


def _geometry_type_detail(schema: str, table: str) -> str:
    """Tipo PostGIS normalizado: point, multipoint, line, multiline, polygon, multipolygon."""
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT type FROM geometry_columns
                 WHERE f_table_schema = %s AND f_table_name = %s AND f_geometry_column = 'the_geom'
                """,
                (schema, table),
            )
            row = cur.fetchone()
    if not row or not row.get("type"):
        return "point"
    gtype = str(row["type"]).upper().replace(" ", "")
    if "MULTILINE" in gtype:
        return "multiline"
    if "LINE" in gtype:
        return "line"
    if "MULTIPOLYGON" in gtype:
        return "multipolygon"
    if "POLYGON" in gtype:
        return "polygon"
    if "MULTIPOINT" in gtype:
        return "multipoint"
    return "point"


def _list_columns(schema: str, table: str) -> List[Dict[str, str]]:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type, udt_name
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position
                """,
                (schema, table),
            )
            rows = cur.fetchall()
    skip = {"the_geom", "geom", "wkb_geometry"}
    return [
        {
            "name": r["column_name"],
            "type": r["data_type"],
            "udt": r["udt_name"],
        }
        for r in rows
        if (r["column_name"] or "").lower() not in skip
        and r["udt_name"] not in ("geometry", "geography")
    ]


def _feature_count(schema: str, table: str) -> int:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f'SELECT COUNT(*) AS n FROM "{schema}"."{table}"')
            row = cur.fetchone()
    return int(row["n"]) if row else 0


def import_shapefile(
    content: bytes,
    filename: str,
    table_hint: Optional[str] = None,
    dbf_encoding: Optional[str] = None,
) -> Dict[str, Any]:
    if not content:
        raise ValueError("EMPTY_FILE")
    safe_filename = Path(filename or "upload").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".shp", ".zip"):
        raise ValueError("UNSUPPORTED_FORMAT")

    if suffix == ".shp":
        return import_shapefile_target(
            content,
            safe_filename,
            shp_relpath=safe_filename,
            table_name=table_hint or Path(safe_filename).stem,
            dbf_encoding=dbf_encoding,
        )

    with tempfile.TemporaryDirectory(prefix="visor_shp_") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / safe_filename
        archive.write_bytes(content)
        dest = tmp_path / "extract"
        dest.mkdir(parents=True)
        with zipfile.ZipFile(archive, "r") as zf:
            _safe_zip_extract(zf, dest)
        shp_path = _find_shp_file(dest)
        shp_relpath = shp_path.relative_to(dest).as_posix()
        # Re-stage via ZIP content path (import_shapefile_target re-extrae el zip).
        return import_shapefile_target(
            content,
            safe_filename,
            shp_relpath=shp_relpath,
            table_name=table_hint or shp_path.stem,
            dbf_encoding=dbf_encoding,
        )
