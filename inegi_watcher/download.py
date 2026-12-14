"""Fase 2: descarga ZIP estatal del Marco a staging (sin unpack/apply)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.scrape import (
    annotate_latest_eligibility,
    build_ficha_url,
    build_state_zip_url,
    scrape_catalog,
    select_canonical_latest,
    state_zip_url_candidates,
)
from inegi_watcher.sources import DEFAULT_SOURCE_ID, normalize_source_id, pipeline_kind
from inegi_watcher.territory import require_territory


STAGING_ENV = "INEGI_WATCHER_STAGING_DIR"
_PROGRESS_LOCK = threading.Lock()
_DOWNLOAD_LOCK = threading.Lock()
_download_threads: Dict[str, threading.Thread] = {}


def _enrich_item(profile: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    upc = str(item.get("upc") or "")
    out = dict(item)
    if upc:
        out["ficha_url"] = build_ficha_url(profile, upc)
        out["state_zip_url"] = build_state_zip_url(profile, upc)
    return out


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def data_root() -> Path:
    """Raíz data/inegi_watcher (sin /staging)."""
    env = (os.getenv(STAGING_ENV) or "").strip()
    if env:
        p = Path(env)
        # Si el env apunta a .../staging o .../{source}/staging, subir a raíz watcher
        if p.name == "staging":
            parent = p.parent
            if parent.name in (
                DEFAULT_SOURCE_ID,
                "colonias_dcah",
                "localidades_ageeml",
                "denue",
            ) or parent.name.endswith("_dcah") or parent.name.endswith(
                "_ageeml"
            ) or parent.name.endswith("_denue"):
                return parent.parent
            return parent
        return p
    here = Path(__file__).resolve()
    repo = here.parents[1]  # app_api/
    candidates = [
        Path("/data/inegi_watcher"),
        repo.parent / "data" / "inegi_watcher",
        repo / "data" / "inegi_watcher",
    ]
    for c in candidates:
        if c.is_dir() or c.parent.is_dir():
            return c
    return candidates[1]


def _staging_base(source_id: Optional[str] = None) -> Path:
    """Carpeta staging clásica de la fuente (sin la subcarpeta de instancia)."""
    sid = normalize_source_id(source_id or get_source_id())
    root = data_root()
    modern = root / sid / "staging"
    if sid == DEFAULT_SOURCE_ID:
        legacy = root / "staging"
        if legacy.is_dir() and not modern.is_dir():
            return legacy
        env = (os.getenv(STAGING_ENV) or "").strip()
        if env:
            env_p = Path(env)
            if env_p.name == "staging" and env_p.is_dir() and not modern.is_dir():
                return env_p
    return modern


def _staging_instance_key() -> str:
    try:
        from amigo.session_instance import get_instance_key

        key = (get_instance_key() or "").strip()
    except Exception:  # noqa: BLE001
        key = ""
    return key or "impl"


def _is_impl_key(key: str) -> bool:
    """Sin sesión (``impl``) o la entidad de la BD impl (AMIGO-12-GRO → 12)."""
    if key in ("", "impl"):
        return True
    ent = ""
    try:
        from amigo.session_instance import ent_from_connection_key

        ent = ent_from_connection_key(key)
    except Exception:  # noqa: BLE001
        return False
    if not ent:
        return False
    try:
        from amigo.martin.instances import impl_database_name

        parts = str(impl_database_name() or "").split("-")
        return len(parts) >= 2 and parts[1] == ent
    except Exception:  # noqa: BLE001
        return False


def staging_root(source_id: Optional[str] = None) -> Path:
    """
    Staging por fuente **y por instancia** (B7): ``{base}/{connection_key|impl}``.

    Compat de transición: la instancia principal (o sin sesión) sigue leyendo el
    layout viejo (``{base}`` sin subcarpeta) mientras exista.
    """
    base = _staging_base(source_id)
    key = _staging_instance_key()
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
    modern = base / safe
    if modern.is_dir():
        return modern
    if _is_impl_key(key) and base.is_dir():
        return base
    return modern


def artifact_dir(upc: str, cve_ent: str, slug: str) -> Path:
    safe_upc = "".join(ch for ch in str(upc) if ch.isalnum())
    return staging_root() / safe_upc / f"{str(cve_ent).zfill(2)}_{slug}"


def instance_staging_root(source_id: Optional[str] = None) -> Path:
    """Staging de la instancia de la sesión (tras B7 es el mismo de ``staging_root``)."""
    return staging_root(source_id)


def progress_path() -> Path:
    return staging_root() / "download_progress.json"


def write_progress(payload: Dict[str, Any]) -> Dict[str, Any]:
    root = staging_root()
    root.mkdir(parents=True, exist_ok=True)
    data = {
        **(payload or {}),
        "updated_at": _utc_now_iso(),
        "staging_root": str(root),
    }
    if data.get("bytes_total") and data.get("bytes_done") is not None:
        total = int(data["bytes_total"])
        done = int(data["bytes_done"])
        data["percent"] = round(100.0 * done / total, 1) if total > 0 else None
        data["bytes_done_human"] = format_bytes(done)
        data["bytes_total_human"] = format_bytes(total)
    with _PROGRESS_LOCK:
        progress_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return data


def read_progress() -> Optional[Dict[str, Any]]:
    path = progress_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; download; contacto institucional)"
    )


def _download_timeout(profile: Dict[str, Any]) -> int:
    try:
        return max(60, min(14_400, int(profile.get("download_timeout_seconds") or 7200)))
    except (TypeError, ValueError):
        return 7200


def format_bytes(n: Optional[int]) -> str:
    if n is None or n < 0:
        return "?"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"


def _looks_like_zip_type(content_type: Optional[str]) -> bool:
    ct = (content_type or "").lower()
    if not ct:
        return False
    if "html" in ct or "text/plain" in ct or "json" in ct:
        return False
    return any(
        token in ct
        for token in ("zip", "octet-stream", "application/x-zip", "binary")
    )


def _parse_size_from_headers(headers: Dict[str, str]) -> Optional[int]:
    cr = headers.get("content-range") or ""
    if "/" in cr:
        tail = cr.split("/")[-1].strip()
        if tail.isdigit():
            return int(tail)
    length = headers.get("content-length")
    if length and str(length).isdigit():
        return int(length)
    return None


def _finalize_probe(url: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    """Marca ok solo si parece ZIP real; avisa si el tamaño parece nacional."""
    out = dict(raw)
    out["url"] = url
    size = out.get("content_length")
    ct = out.get("content_type")
    # HEAD de INEGI a veces responde 200 text/html sin tamaño → no es ZIP
    if out.get("ok") and (not _looks_like_zip_type(ct) or size is None):
        out["ok"] = False
        out["error"] = out.get("error") or "NOT_ZIP_OR_NO_SIZE"
        out["message"] = (
            f"Respuesta no es ZIP usable (type={ct or '?'}, size={format_bytes(size)}). "
            "Use probe Range."
        )
    if out.get("ok") and isinstance(size, int):
        out["content_length_human"] = format_bytes(size)
        # Nacional _s.zip ~2.7–3 GB; estatal Guerrero ~110 MB
        if size >= 500 * 1024 * 1024:
            out["size_warning"] = (
                "El archivo supera 500 MB: revise que no sea el ZIP nacional (*_s.zip)."
            )
        elif size < 1024 * 1024:
            out["size_warning"] = "El archivo pesa menos de 1 MB; posible error de URL."
    return out


def head_state_zip(url: str, *, profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Valida URL y tamaño del ZIP estatal.
    INEGI suele responder HEAD con text/html sin Content-Length; el tamaño
    real sale con GET Range bytes=0-0 (p. ej. Guerrero ~116 MB, nacional ~2.7 GB).
    """
    timeout = min(60, _download_timeout(profile))
    # Preferir Range: es la única forma fiable de obtener tamaño + tipo ZIP
    ranged = _probe_with_range(url, profile=profile, timeout=timeout)
    if ranged.get("ok") and ranged.get("content_length") and _looks_like_zip_type(
        ranged.get("content_type")
    ):
        return _finalize_probe(url, ranged)

    req = Request(url, method="HEAD", headers={"User-Agent": _ua(profile)})
    try:
        with urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            length = _parse_size_from_headers(headers)
            head_result = {
                "ok": True,
                "http_status": getattr(resp, "status", None) or 200,
                "url": url,
                "content_length": length,
                "content_type": headers.get("content-type"),
                "accept_ranges": headers.get("accept-ranges"),
                "probed_via": "head",
            }
    except HTTPError as exc:
        if exc.code in (403, 405, 501):
            return _finalize_probe(
                url, ranged if ranged.get("http_status") else {
                    "ok": False,
                    "http_status": exc.code,
                    "url": url,
                    "error": f"HTTP {exc.code}",
                    "message": str(exc.reason or exc),
                }
            )
        return {
            "ok": False,
            "http_status": exc.code,
            "url": url,
            "error": f"HTTP {exc.code}",
            "message": str(exc.reason or exc),
        }
    except URLError as exc:
        return {
            "ok": False,
            "http_status": None,
            "url": url,
            "error": "URL_ERROR",
            "message": str(exc.reason or exc),
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": None,
            "url": url,
            "error": "HEAD_FAILED",
            "message": str(exc),
        }

    finalized_head = _finalize_probe(url, head_result)
    if finalized_head.get("ok"):
        return finalized_head
    # HEAD engañoso (HTML) → usar Range si trajo tamaño ZIP
    if ranged.get("content_length") and _looks_like_zip_type(ranged.get("content_type")):
        return _finalize_probe(url, {**ranged, "ok": True})
    if ranged.get("ok") is False and ranged.get("error"):
        return _finalize_probe(url, ranged)
    return finalized_head


def _probe_with_range(url: str, *, profile: Dict[str, Any], timeout: int) -> Dict[str, Any]:
    req = Request(
        url,
        headers={"User-Agent": _ua(profile), "Range": "bytes=0-0"},
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            size = _parse_size_from_headers(headers)
            # Primer byte debe ser 'P' de PK\x03\x04 si es ZIP
            chunk = resp.read(4) or b""
            magic_ok = chunk.startswith(b"PK") or chunk[:1] == b"P"
            ct = headers.get("content-type")
            ok = bool(size) and (_looks_like_zip_type(ct) or magic_ok)
            return {
                "ok": ok,
                "http_status": getattr(resp, "status", None) or 206,
                "url": url,
                "content_length": size,
                "content_type": ct,
                "accept_ranges": headers.get("accept-ranges"),
                "probed_via": "range",
                "zip_magic": magic_ok,
                "message": None
                if ok
                else "Range no devolvió ZIP con tamaño conocido.",
            }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": None,
            "url": url,
            "error": "PROBE_FAILED",
            "message": str(exc),
        }


def _resolve_download_target(
    *,
    upc: Optional[str] = None,
) -> Dict[str, Any]:
    """Resuelve UPC/URL/probe/territorio. No descarga."""
    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {
            "ok": False,
            "status": "territory_missing",
            "message": str(exc),
            "ran_at": _utc_now_iso(),
        }
    cve_ent = terr["cve_ent"]
    slug = terr["slug"]

    item: Optional[Dict[str, Any]] = None
    chosen_upc = (upc or "").strip() or None
    if not chosen_upc:
        last = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
        latest = last.get("latest") if isinstance(last.get("latest"), dict) else None
        if latest and latest.get("upc"):
            item = _enrich_item(profile, latest)
            chosen_upc = str(item["upc"])
        else:
            scraped = scrape_catalog(profile)
            annotated = annotate_latest_eligibility(
                list(scraped.get("items") or []), profile
            )
            latest = select_canonical_latest(annotated, profile)
            if not latest or not latest.get("upc"):
                return {
                    "ok": False,
                    "status": "no_canonical_latest",
                    "message": "No hay latest canónico para descargar. Ejecute dry-run.",
                    "ran_at": _utc_now_iso(),
                }
            item = _enrich_item(profile, latest)
            chosen_upc = str(item["upc"])
    else:
        item = _enrich_item(
            profile,
            {"upc": chosen_upc, "title": None, "edition": None},
        )

    candidates = state_zip_url_candidates(profile, chosen_upc)
    if not candidates:
        url = build_state_zip_url(profile, chosen_upc)
        candidates = [url] if url else []
    probe: Dict[str, Any] = {"ok": False}
    url = candidates[0] if candidates else ""
    tried: List[Dict[str, Any]] = []
    for cand in candidates:
        p = head_state_zip(cand, profile=profile)
        tried.append({"url": cand, "ok": bool(p.get("ok")), "status": p.get("status")})
        if p.get("ok") and p.get("content_length"):
            # Preferir ZIP estatal (< 500 MB); descartar nacionales enormes
            size = int(p.get("content_length") or 0)
            if size > 500 * 1024 * 1024:
                tried[-1]["skip"] = "too_large_likely_national"
                continue
            url = cand
            probe = p
            break
        if p.get("ok"):
            url = cand
            probe = p
            break
    if not probe.get("ok") and candidates:
        url = candidates[0]
        probe = head_state_zip(url, profile=profile)
    if item:
        item["state_zip_url"] = url

    meta_base = {
        "upc": chosen_upc,
        "cve_ent": cve_ent,
        "slug": slug,
        "url": url,
        "title": (item or {}).get("title"),
        "edition": (item or {}).get("edition"),
        "probed_at": _utc_now_iso(),
        "probe": probe,
        "url_candidates_tried": tried,
        "source_id": get_source_id(),
    }
    return {
        "ok": True,
        "profile": profile,
        "meta_base": meta_base,
        "probe": probe,
        "cve_ent": cve_ent,
        "slug": slug,
        "chosen_upc": chosen_upc,
        "url": url,
    }


def _persist_last_download(artifact: Dict[str, Any], status: str) -> None:
    profile = load_profile()
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    profile["last_download"] = {
        **(last_dl or {}),
        **{
            k: artifact.get(k)
            for k in (
                "upc",
                "edition",
                "title",
                "path",
                "bytes",
                "bytes_human",
                "sha256",
                "downloaded_at",
                "url",
                "cve_ent",
                "slug",
            )
        },
        "status": status,
    }
    save_profile(profile)


def _run_download_job(
    *,
    meta_base: Dict[str, Any],
    probe: Dict[str, Any],
    force: bool,
) -> Dict[str, Any]:
    """Descarga síncrona con escritura de progreso (para hilo o llamada directa)."""
    chosen_upc = str(meta_base["upc"])
    cve_ent = str(meta_base["cve_ent"])
    slug = str(meta_base["slug"])
    url = str(meta_base["url"])
    total = probe.get("content_length")
    dest_dir = artifact_dir(chosen_upc, cve_ent, slug)
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{cve_ent}_{slug}.zip"
    zip_path = dest_dir / zip_name
    meta_path = dest_dir / "meta.json"

    if zip_path.is_file() and not force:
        size = zip_path.stat().st_size
        existing: Dict[str, Any] = {}
        if meta_path.is_file():
            try:
                existing = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        artifact = {
            **meta_base,
            **existing,
            "path": str(zip_path),
            "bytes": size,
            "bytes_human": format_bytes(size),
            "staging_root": str(staging_root()),
        }
        write_progress(
            {
                "status": "already_present",
                "upc": chosen_upc,
                "url": url,
                "path": str(zip_path),
                "bytes_done": size,
                "bytes_total": size,
                "message": "ZIP ya estaba en staging.",
            }
        )
        _persist_last_download(artifact, "already_present")
        return {
            "ok": True,
            "status": "already_present",
            "message": (
                f"ZIP ya en staging ({format_bytes(size)}). "
                "Use force=true para re-descargar."
            ),
            "artifact": artifact,
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    profile = load_profile()
    timeout = _download_timeout(profile)
    req = Request(url, headers={"User-Agent": _ua(profile)})
    sha = hashlib.sha256()
    bytes_written = 0
    tmp_path = dest_dir / f".{zip_name}.partial"
    write_progress(
        {
            "status": "downloading",
            "upc": chosen_upc,
            "cve_ent": cve_ent,
            "slug": slug,
            "url": url,
            "path": str(zip_path),
            "bytes_done": 0,
            "bytes_total": total,
            "message": "Descargando ZIP estatal…",
        }
    )
    try:
        with urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out:
            # Si Range no dio total, intentar Content-Length del GET
            if not total:
                try:
                    hdr_len = resp.headers.get("Content-Length")
                    if hdr_len and str(hdr_len).isdigit():
                        total = int(hdr_len)
                except Exception:
                    total = None
            last_write = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                sha.update(chunk)
                bytes_written += len(chunk)
                # Actualizar progreso cada ~1 MB
                if bytes_written - last_write >= 1024 * 1024 or not total:
                    last_write = bytes_written
                    write_progress(
                        {
                            "status": "downloading",
                            "upc": chosen_upc,
                            "cve_ent": cve_ent,
                            "slug": slug,
                            "url": url,
                            "path": str(zip_path),
                            "bytes_done": bytes_written,
                            "bytes_total": total,
                            "message": "Descargando ZIP estatal…",
                        }
                    )
        tmp_path.replace(zip_path)
    except Exception as exc:
        if tmp_path.is_file():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        write_progress(
            {
                "status": "error",
                "upc": chosen_upc,
                "url": url,
                "bytes_done": bytes_written,
                "bytes_total": total,
                "error": str(exc),
                "message": f"Error de descarga: {exc}",
            }
        )
        return {
            "ok": False,
            "status": "download_failed",
            "message": str(exc),
            "artifact": meta_base,
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    artifact = {
        **meta_base,
        "path": str(zip_path),
        "bytes": bytes_written,
        "bytes_human": format_bytes(bytes_written),
        "sha256": sha.hexdigest(),
        "downloaded_at": _utc_now_iso(),
        "staging_root": str(staging_root()),
    }
    meta_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
    _persist_last_download(artifact, "downloaded")
    write_progress(
        {
            "status": "done",
            "upc": chosen_upc,
            "cve_ent": cve_ent,
            "slug": slug,
            "url": url,
            "path": str(zip_path),
            "bytes_done": bytes_written,
            "bytes_total": bytes_written if not total else total,
            "sha256": artifact["sha256"],
            "message": f"ZIP guardado ({format_bytes(bytes_written)}).",
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"ZIP guardado ({format_bytes(bytes_written)}) en {zip_path}",
        "artifact": artifact,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def download_state_zip(
    *,
    upc: Optional[str] = None,
    dry_run: bool = False,
    force: bool = False,
    background: bool = True,
) -> Dict[str, Any]:
    """
    Descarga el ZIP estatal al staging.
    - dry_run=True → solo probe (tamaño real vía Range).
    - background=True (default) → arranca hilo y responde al instante; poll GET /download.
    AGEEML: descarga tabular GAIA/CSV (no ZIP Marco).
    """
    sid = get_source_id()
    if pipeline_kind(sid) == "denue":
        from inegi_watcher.denue_fetch import download_denue_zip

        if dry_run:
            from inegi_watcher.denue_fetch import probe_denue_zip

            profile = load_profile()
            probe = probe_denue_zip(profile)
            return {
                "ok": bool(probe.get("ok")),
                "status": "probe" if probe.get("ok") else "probe_failed",
                "message": probe.get("message"),
                "error": probe.get("error"),
                "hint": probe.get("hint"),
                "probe": probe,
                "url": probe.get("url"),
                "dry_run": True,
                "source_id": sid,
                "ran_at": _utc_now_iso(),
            }

        def _denue_job() -> Dict[str, Any]:
            result = download_denue_zip(profile=load_profile(), force=bool(force))
            return result

        if not background:
            return _denue_job()

        def _denue_worker() -> None:
            with source_context(sid):
                try:
                    _denue_job()
                except Exception as exc:  # noqa: BLE001
                    write_progress(
                        {
                            "status": "error",
                            "phase": "error",
                            "progress": 100,
                            "label": f"DENUE download falló: {exc}"[:400],
                            "error": str(exc)[:800],
                            "source_id": sid,
                        }
                    )

        from inegi_watcher.context import context_thread

        t = context_thread(
            _denue_worker, name=f"inegi-watcher-denue-{sid}", daemon=True
        )
        t.start()
        write_progress(
            {
                "status": "queued",
                "phase": "download",
                "progress": 1,
                "label": "Descarga DENUE en cola…",
                "source_id": sid,
            }
        )
        return {
            "ok": True,
            "status": "download_started",
            "message": "Descarga DENUE iniciada; consulte progreso.",
            "async": True,
            "source_id": sid,
            "progress": read_progress(),
        }

    if pipeline_kind(sid) == "ageeml":
        from inegi_watcher.ageeml_fetch import (
            download_ageeml_tabular,
            latest_tabular_path,
            tabular_staging_dir,
        )

        profile = load_profile()
        if dry_run:
            existing = latest_tabular_path(profile)
            mode = str(profile.get("ageeml_fetch_mode") or "gaia")
            return {
                "ok": True,
                "status": "probe_ok",
                "message": (
                    f"AGEEML modo={mode}: "
                    + (
                        f"ya hay tabular {existing.name}"
                        if existing
                        else "sin tabular en staging; la descarga usará GAIA/upload"
                    )
                ),
                "dry_run": True,
                "source_id": sid,
                "artifact": {
                    "path": str(existing) if existing else None,
                    "bytes": existing.stat().st_size if existing else None,
                    "bytes_human": format_bytes(existing.stat().st_size)
                    if existing
                    else None,
                    "url": None,
                    "staging_dir": str(tabular_staging_dir(profile)),
                    "format": existing.suffix.lstrip(".").lower() if existing else None,
                },
                "progress": read_progress(),
                "ran_at": _utc_now_iso(),
            }

        def _ageeml_job() -> Dict[str, Any]:
            write_progress(
                {
                    "status": "downloading",
                    "message": "Descargando localidades AGEEML (GAIA)…",
                    "source_id": sid,
                }
            )
            result = download_ageeml_tabular(profile=load_profile())
            art = result.get("artifact") if isinstance(result.get("artifact"), dict) else {}
            write_progress(
                {
                    "status": "done" if result.get("ok") else "error",
                    "path": art.get("path"),
                    "bytes_done": art.get("bytes") or 0,
                    "bytes_total": art.get("bytes"),
                    "message": result.get("message"),
                    "source_id": sid,
                }
            )
            return {**result, "progress": read_progress(), "source_id": sid}

        if not background:
            return _ageeml_job()

        with _DOWNLOAD_LOCK:
            cur = _download_threads.get(sid)
            if cur is not None and cur.is_alive():
                return {
                    "ok": True,
                    "status": "download_in_progress",
                    "message": "Ya hay una descarga AGEEML en curso; consulte el progreso.",
                    "source_id": sid,
                    "progress": read_progress(),
                    "ran_at": _utc_now_iso(),
                }
            write_progress(
                {
                    "status": "starting",
                    "message": "Iniciando descarga AGEEML (GAIA)…",
                    "source_id": sid,
                }
            )

            def _worker() -> None:
                with source_context(sid):
                    try:
                        _ageeml_job()
                    except Exception as exc:  # noqa: BLE001
                        write_progress(
                            {
                                "status": "error",
                                "error": str(exc),
                                "message": f"Error AGEEML: {exc}",
                                "source_id": sid,
                            }
                        )

            from inegi_watcher.context import context_thread

            t = context_thread(
                _worker, name=f"inegi-watcher-ageeml-{sid}", daemon=True
            )
            _download_threads[sid] = t
            t.start()

        return {
            "ok": True,
            "status": "download_started",
            "message": (
                "Descarga AGEEML iniciada (GAIA → CSV). "
                "El panel se actualiza solo; puede salir y volver."
            ),
            "source_id": sid,
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    resolved = _resolve_download_target(upc=upc)
    if not resolved.get("ok"):
        return resolved

    meta_base = resolved["meta_base"]
    probe = resolved["probe"]
    cve_ent = resolved["cve_ent"]
    slug = resolved["slug"]

    if dry_run:
        size = probe.get("content_length")
        human = probe.get("content_length_human") or format_bytes(size)
        warn = probe.get("size_warning")
        if probe.get("ok"):
            msg = (
                f"ZIP estatal accesible ({human}"
                f"{f', {size} bytes' if size else ''}) · {cve_ent}_{slug}.zip"
            )
            if warn:
                msg = f"{msg} — AVISO: {warn}"
        else:
            msg = probe.get("message") or "No se pudo validar el ZIP estatal."
        return {
            "ok": bool(probe.get("ok")),
            "status": "probe_ok" if probe.get("ok") else "probe_failed",
            "message": msg,
            "dry_run": True,
            "source_id": sid,
            "artifact": {
                **meta_base,
                "bytes": size,
                "bytes_human": human if probe.get("ok") else None,
            },
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    if not probe.get("ok"):
        return {
            "ok": False,
            "status": "probe_failed",
            "message": probe.get("message") or "URL del ZIP no accesible.",
            "source_id": sid,
            "artifact": meta_base,
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    if not background:
        return _run_download_job(meta_base=meta_base, probe=probe, force=force)

    with _DOWNLOAD_LOCK:
        cur = _download_threads.get(sid)
        if cur is not None and cur.is_alive():
            prog = read_progress() or {}
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga en curso; consulte el progreso.",
                "source_id": sid,
                "artifact": meta_base,
                "progress": prog,
                "ran_at": _utc_now_iso(),
            }

        write_progress(
            {
                "status": "starting",
                "upc": meta_base.get("upc"),
                "cve_ent": cve_ent,
                "slug": slug,
                "url": meta_base.get("url"),
                "bytes_done": 0,
                "bytes_total": probe.get("content_length"),
                "message": "Iniciando descarga…",
                "source_id": sid,
            }
        )

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(meta_base=meta_base, probe=probe, force=force)
                except Exception as exc:
                    write_progress(
                        {
                            "status": "error",
                            "upc": meta_base.get("upc"),
                            "url": meta_base.get("url"),
                            "error": str(exc),
                            "message": f"Error: {exc}",
                            "source_id": sid,
                        }
                    )

        from inegi_watcher.context import context_thread

        t = context_thread(
            _worker, name=f"inegi-watcher-download-{sid}", daemon=True
        )
        _download_threads[sid] = t
        t.start()

    size = probe.get("content_length")
    return {
        "ok": True,
        "status": "download_started",
        "message": (
            f"Descarga iniciada ({format_bytes(size)}). "
            "El panel se actualiza solo; puede salir y volver."
        ),
        "artifact": {
            **meta_base,
            "bytes": size,
            "bytes_human": format_bytes(size) if size else None,
        },
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def last_download_payload() -> Dict[str, Any]:
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else None
    progress = read_progress()
    file_exists = None
    if isinstance(ld, dict) and ld.get("path"):
        file_exists = Path(str(ld["path"])).is_file()
        ld = {
            **ld,
            "file_exists": file_exists,
            "bytes_human": ld.get("bytes_human") or format_bytes(ld.get("bytes")),
        }
        if not file_exists:
            ld = {
                **ld,
                "status": "missing_on_disk",
                "status_note": (
                    "Metadatos en perfil, pero el ZIP no está en disco. "
                    "Re-descargue (volumen ./data/inegi_watcher)."
                ),
            }
    return {
        "ok": True,
        "staging_root": str(staging_root()),
        "last_download": ld,
        "last_package": profile.get("last_package"),
        "progress": progress,
        "file_exists": file_exists,
    }


def _is_under_staging(path: Path) -> bool:
    for root in (staging_root(), _staging_base()):
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def delete_staging(
    *,
    upc: Optional[str] = None,
    include_packages: bool = False,
) -> Dict[str, Any]:
    """
    Borra manualmente el artefacto de staging del UPC (ZIP + meta + inventory).
    No borra mientras haya descarga en curso.
    include_packages=True también elimina paquetes bandeja generados para ese UPC.
    """
    import shutil

    sid = get_source_id()
    prog = read_progress() or {}
    if prog.get("status") in ("starting", "downloading"):
        return {
            "ok": False,
            "status": "download_in_progress",
            "message": "Hay una descarga en curso; espere a que termine antes de borrar.",
            "progress": prog,
            "ran_at": _utc_now_iso(),
        }
    cur = _download_threads.get(sid)
    if cur is not None and cur.is_alive():
        return {
            "ok": False,
            "status": "download_in_progress",
            "message": "Hay una descarga en curso; espere a que termine antes de borrar.",
            "progress": prog,
            "ran_at": _utc_now_iso(),
        }

    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {
            "ok": False,
            "status": "territory_missing",
            "message": str(exc),
            "ran_at": _utc_now_iso(),
        }

    chosen = (upc or "").strip() or None
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    if not chosen:
        chosen = str(ld.get("upc") or "").strip() or None

    # DENUE: borra ZIP staging + paquetes denue-*
    if pipeline_kind(sid) == "denue" and not chosen:
        deleted: List[str] = []
        packages_deleted: List[str] = []
        from inegi_watcher.denue_fetch import denue_staging_dir

        d_dir = denue_staging_dir(profile)
        if d_dir.is_dir() and _is_under_staging(d_dir):
            for child in list(d_dir.iterdir()):
                if child.is_file():
                    child.unlink()
                    deleted.append(str(child))
        hint = ld.get("path")
        if hint:
            p = Path(str(hint))
            if p.is_file() and _is_under_staging(p):
                try:
                    p.unlink()
                    deleted.append(str(p))
                except OSError:
                    pass
        pkg_root = staging_root() / "packages"
        if include_packages and pkg_root.is_dir() and _is_under_staging(pkg_root):
            for child in pkg_root.iterdir():
                if child.is_dir() and child.name.lower().startswith("denue-"):
                    if _is_under_staging(child):
                        shutil.rmtree(child)
                        packages_deleted.append(str(child))
        profile["last_download"] = None
        profile["last_package"] = None if include_packages else profile.get("last_package")
        profile["last_deliver"] = None
        write_progress(
            {
                "status": "idle",
                "upc": None,
                "message": "Staging DENUE borrado.",
                "bytes_done": 0,
                "bytes_total": None,
                "source_id": sid,
            }
        )
        save_profile(profile)
        return {
            "ok": True,
            "status": "deleted",
            "message": (
                f"DENUE: {len(deleted)} archivo(s)"
                + (
                    f", {len(packages_deleted)} paquete(s)"
                    if packages_deleted
                    else ""
                )
            ),
            "deleted": deleted,
            "packages_deleted": packages_deleted,
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }

    # AGEEML: sin UPC; borra staging tabular + paquetes ageeml-
    if pipeline_kind(sid) == "ageeml" and not chosen:
        deleted: List[str] = []
        packages_deleted: List[str] = []
        from inegi_watcher.ageeml_fetch import tabular_staging_dir

        tab_dir = tabular_staging_dir(profile)
        if tab_dir.is_dir() and _is_under_staging(tab_dir):
            for child in list(tab_dir.iterdir()):
                if child.is_file():
                    child.unlink()
                    deleted.append(str(child))
        # También limpia CSV/DBF sueltos bajo staging si last_download apunta fuera
        hint = ld.get("path")
        if hint:
            p = Path(str(hint))
            if p.is_file() and _is_under_staging(p):
                try:
                    p.unlink()
                    deleted.append(str(p))
                except OSError:
                    pass
        pkg_root = staging_root() / "packages"
        # Por defecto en AGEEML conviene borrar packages si se pide include_packages;
        # si el operador confirma include, borra ageeml-*.
        if include_packages and pkg_root.is_dir() and _is_under_staging(pkg_root):
            for child in pkg_root.iterdir():
                if child.is_dir() and child.name.lower().startswith("ageeml-"):
                    if _is_under_staging(child):
                        shutil.rmtree(child)
                        packages_deleted.append(str(child))
        profile["last_download"] = None
        profile["last_package"] = None if include_packages else profile.get("last_package")
        # Evita que el panel Studio “resurja” el resumen de entrega tras F5
        profile["last_deliver"] = None
        write_progress(
            {
                "status": "idle",
                "upc": None,
                "message": "Staging AGEEML borrado.",
                "bytes_done": 0,
                "bytes_total": None,
            }
        )
        # Limpia progreso de deliver/pipeline en disco
        for name in ("deliver_progress.json", "pipeline_progress.json"):
            prog_file = staging_root() / name
            if prog_file.is_file() and _is_under_staging(prog_file):
                try:
                    prog_file.unlink()
                except OSError:
                    pass
        save_profile(profile)
        return {
            "ok": True,
            "status": "deleted" if (deleted or packages_deleted) else "already_clean",
            "message": (
                f"Borrado staging AGEEML: {len(deleted)} archivo(s)"
                + (f", {len(packages_deleted)} paquete(s)" if packages_deleted else "")
                + ". Panel de última entrega limpiado (reportes en deliver_reports/)."
            ),
            "upc": None,
            "deleted": deleted,
            "packages_deleted": packages_deleted,
            "ran_at": _utc_now_iso(),
        }

    if not chosen:
        return {
            "ok": False,
            "status": "nothing_to_delete",
            "message": "No hay UPC en last_download ni en la petición.",
            "ran_at": _utc_now_iso(),
        }

    cve_ent = terr["cve_ent"]
    slug = terr["slug"]
    dest = artifact_dir(chosen, cve_ent, slug)
    deleted = []
    if dest.is_dir() and _is_under_staging(dest):
        shutil.rmtree(dest)
        deleted.append(str(dest))
    elif (dest / f"{cve_ent}_{slug}.zip").is_file():
        # por si solo queda el zip
        pass

    packages_deleted = []
    if include_packages:
        pkg_root = staging_root() / "packages"
        upc_tail = chosen[-8:] if len(chosen) >= 8 else chosen
        if pkg_root.is_dir() and _is_under_staging(pkg_root):
            for child in pkg_root.iterdir():
                if not child.is_dir():
                    continue
                # package_id: mg-{ed}-{cve_ent}-{upc8}
                name = child.name.lower()
                if chosen in name or (upc_tail and upc_tail in name):
                    if _is_under_staging(child):
                        shutil.rmtree(child)
                        packages_deleted.append(str(child))

    # Limpiar bitácora si coincide
    if str(ld.get("upc") or "") == chosen:
        profile["last_download"] = None
    lp = profile.get("last_package") if isinstance(profile.get("last_package"), dict) else {}
    if include_packages and (
        str(lp.get("upc") or "") == chosen
        or (chosen and chosen in str(lp.get("package_id") or ""))
    ):
        profile["last_package"] = None
    # Evita que F5 vuelva a pintar el panel de entrega como si el ZIP siguiera
    profile["last_deliver"] = None
    # Progress idle
    if str(prog.get("upc") or "") == chosen:
        write_progress(
            {
                "status": "idle",
                "upc": None,
                "message": "Staging borrado manualmente.",
                "bytes_done": 0,
                "bytes_total": None,
            }
        )
    for name in ("deliver_progress.json", "pipeline_progress.json"):
        prog_file = staging_root() / name
        if prog_file.is_file() and _is_under_staging(prog_file):
            try:
                prog_file.unlink()
            except OSError:
                pass
    save_profile(profile)

    if not deleted and not packages_deleted:
        return {
            "ok": True,
            "status": "already_clean",
            "message": f"No había carpeta de staging para UPC {chosen}.",
            "upc": chosen,
            "deleted": [],
            "packages_deleted": [],
            "ran_at": _utc_now_iso(),
        }

    return {
        "ok": True,
        "status": "deleted",
        "message": (
            f"Borrado staging UPC {chosen}: {len(deleted)} carpeta(s)"
            + (f", {len(packages_deleted)} paquete(s)" if packages_deleted else "")
            + "."
        ),
        "upc": chosen,
        "deleted": deleted,
        "packages_deleted": packages_deleted,
        "ran_at": _utc_now_iso(),
    }
