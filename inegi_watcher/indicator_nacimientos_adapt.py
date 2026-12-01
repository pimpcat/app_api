"""ZIP/DBF ENR → moldes municipal + nacional (columnas estables naci / por_naci_*)."""

from __future__ import annotations

import json
import logging
import re
import struct
import zipfile
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_nacimientos_fetch import staging_enr_dir
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_nacimientos import (
    PACKAGE_PREFIX,
    TEMPLATE_ID,
    TEMPLATE_ID_NACIONAL,
)

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pad2(v: Any) -> str:
    digits = re.sub(r"\D", "", str(v or ""))
    if not digits:
        return ""
    try:
        n = int(digits)
    except ValueError:
        return ""
    if n < 1 or n > 32:
        return ""
    return str(n).zfill(2)


def _pad3(v: Any) -> str:
    digits = re.sub(r"\D", "", str(v or ""))
    if not digits:
        return ""
    if len(digits) > 3:
        digits = digits[-3:]
    return digits.zfill(3)


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _find_field(fields: List[Tuple[str, str, int]], *candidates: str) -> Optional[str]:
    want = {_norm_key(c) for c in candidates}
    for name, _t, _l in fields:
        if _norm_key(name) in want:
            return name
    return None


def _iter_dbf_rows_from_bytes(data: bytes) -> Tuple[List[Tuple[str, str, int]], Iterable[Dict[str, str]]]:
    if len(data) < 32:
        raise ValueError("DBF demasiado corto")
    num_records = struct.unpack_from("<I", data, 4)[0]
    header_len = struct.unpack_from("<H", data, 8)[0]
    record_len = struct.unpack_from("<H", data, 10)[0]
    fields: List[Tuple[str, str, int]] = []
    offset = 32
    while offset < header_len - 1:
        if data[offset] == 0x0D:
            break
        name = data[offset : offset + 11].split(b"\x00", 1)[0].decode(
            "latin-1", errors="replace"
        )
        ftype = chr(data[offset + 11])
        flen = data[offset + 16]
        fields.append((name.strip(), ftype, flen))
        offset += 32

    def _rows() -> Iterable[Dict[str, str]]:
        pos = header_len
        for _ in range(num_records):
            if pos + record_len > len(data):
                break
            rec = data[pos : pos + record_len]
            pos += record_len
            if rec[0:1] == b"*":
                continue
            cur = 1
            row: Dict[str, str] = {}
            for name, _ftype, flen in fields:
                raw = rec[cur : cur + flen]
                cur += flen
                try:
                    text = raw.decode("cp1252", errors="replace").strip()
                except Exception:  # noqa: BLE001
                    text = raw.decode("latin-1", errors="replace").strip()
                row[name] = text
            yield row

    return fields, _rows()


def find_resid_dbf_in_zip(zip_path: Path) -> Tuple[str, bytes, str, str]:
    """
    Localiza el DBF con Ent_resid + Mun_resid.
    Retorna (member_name, bytes, ent_field, mun_field).
    """
    if not zip_path.is_file():
        raise FileNotFoundError(f"ZIP_NOT_FOUND:{zip_path}")
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".dbf")]
        if not members:
            raise ValueError(f"ZIP_SIN_DBF:{zip_path.name}")
        errors: List[str] = []
        for name in members:
            try:
                blob = zf.read(name)
                fields, _rows = _iter_dbf_rows_from_bytes(blob)
                ent = _find_field(
                    fields,
                    "Ent_resid",
                    "ENT_RESID",
                    "ent_resid",
                    "ENTIDAD_RESID",
                )
                mun = _find_field(
                    fields,
                    "Mun_resid",
                    "MUN_RESID",
                    "mun_resid",
                    "MUNICIPIO_RESID",
                )
                if ent and mun:
                    return name, blob, ent, mun
                errors.append(
                    f"{name}: fields={[f[0] for f in fields[:12]]}… ent={ent} mun={mun}"
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
        raise ValueError(
            "DBF_SIN_ENT_MUN_RESID: ninguno de los DBF del ZIP tiene "
            f"Ent_resid/Mun_resid. Detalle: {'; '.join(errors[:5])}"
        )


def aggregate_residencia(dbf_bytes: bytes, *, ent_field: str, mun_field: str) -> Dict[str, Any]:
    """Cuenta nacimientos por (ent, mun) y por ent (residencia de la madre)."""
    _fields, rows = _iter_dbf_rows_from_bytes(dbf_bytes)
    by_mun: Counter[Tuple[str, str]] = Counter()
    by_ent: Counter[str] = Counter()
    skipped = 0
    total = 0
    for row in rows:
        total += 1
        ent = _pad2(row.get(ent_field))
        mun = _pad3(row.get(mun_field))
        if not ent or not mun:
            skipped += 1
            continue
        by_mun[(ent, mun)] += 1
        by_ent[ent] += 1
    n_pais = int(sum(by_ent.values()))
    return {
        "by_mun": dict(by_mun),
        "by_ent": dict(by_ent),
        "n_pais": n_pais,
        "rows_total": total,
        "rows_skipped": skipped,
        "ent_field": ent_field,
        "mun_field": mun_field,
    }


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import municipal_skeleton_rows

        rows, _special = municipal_skeleton_rows(cve_ent)
        for r in rows:
            cve = _pad3(r.get("cve") or r.get("cve_mun"))
            nom = str(r.get("nom") or r.get("nom_mun") or "").strip()
            if cve:
                out[cve] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("nombres municipales CORE falló: %s", exc)
    return out


def _load_ent_names() -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import nacional_skeleton_rows

        rows, _special = nacional_skeleton_rows()
        for r in rows:
            ent = _pad2(r.get("ent") or r.get("cve_ent"))
            nom = str(r.get("nom") or r.get("nom_ent") or "").strip()
            if ent:
                out[ent] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("nombres entidades CORE falló: %s", exc)
    return out


def build_municipal_rows(
    agg: Dict[str, Any], *, cve_ent: str
) -> List[Dict[str, Any]]:
    ent = _pad2(cve_ent)
    n_ent = int((agg.get("by_ent") or {}).get(ent) or 0)
    names = _load_mun_names(ent)
    by_mun: Dict[Tuple[str, str], int] = agg.get("by_mun") or {}
    # Incluir todos los municipios del skeleton (0 si no hay nacimientos)
    mun_keys = set(names.keys()) | {m for (e, m) in by_mun if e == ent}
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        n = int(by_mun.get((ent, mun)) or 0)
        pct = round(100.0 * n / n_ent, 6) if n_ent > 0 else 0.0
        rows.append(
            {
                "cve_mun": mun,
                "nom_mun": names.get(mun) or "",
                "por_naci_mun": pct,
                "naci_mun": n,
            }
        )
    # Especiales
    rows.append({"cve_mun": "", "nom_mun": "Nacional", "por_naci_mun": None, "naci_mun": None})
    rows.append(
        {
            "cve_mun": "",
            "nom_mun": "Estatal",
            "por_naci_mun": 100.0 if n_ent > 0 else 0.0,
            "naci_mun": n_ent,
        }
    )
    return rows


def build_nacional_rows(agg: Dict[str, Any]) -> List[Dict[str, Any]]:
    names = _load_ent_names()
    by_ent: Dict[str, int] = agg.get("by_ent") or {}
    n_pais = int(agg.get("n_pais") or 0)
    ents = set(names.keys()) | set(by_ent.keys())
    rows: List[Dict[str, Any]] = []
    for ent in sorted(ents, key=lambda x: int(x)):
        n = int(by_ent.get(ent) or 0)
        pct = round(100.0 * n / n_pais, 6) if n_pais > 0 else 0.0
        rows.append(
            {
                "ent": ent,
                "nom_ent": names.get(ent) or "",
                "naci": n,
                "por_naci_ent": pct,
            }
        )
    rows.append(
        {
            "ent": "",
            "nom_ent": "Nacional",
            "naci": n_pais,
            "por_naci_ent": 100.0 if n_pais > 0 else 0.0,
        }
    )
    return rows


def write_molde_municipal_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", "por_naci_mun"])
    for r in rows:
        ws.append(
            [
                str(r.get("cve_mun") or ""),
                r.get("nom_mun") or "",
                r.get("por_naci_mun"),
            ]
        )
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def write_molde_nacional_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["ent", "nom_ent", "naci", "por_naci_ent"])
    for r in rows:
        ws.append(
            [
                str(r.get("ent") or ""),
                r.get("nom_ent") or "",
                r.get("naci"),
                r.get("por_naci_ent"),
            ]
        )
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(2)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _resolve_zip_and_year(profile: Dict[str, Any]) -> Tuple[Path, int, Optional[str]]:
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(last_dl.get("edition") or last_dl.get("data_year") or "").strip()
    published_at = last_dl.get("published_at")
    files = list(last_dl.get("files") or [])
    path = None
    year = None
    if files:
        f0 = files[0] if isinstance(files[0], dict) else {}
        p = Path(str(f0.get("path") or ""))
        if p.is_file():
            path = p
            year = int(f0.get("year") or edition or 0) or None
    if path is None:
        zips = sorted(staging_enr_dir().glob("natalidad_base_datos_*_dbf.zip"), reverse=True)
        if not zips:
            raise FileNotFoundError("ENR_ZIP_MISSING: descargue microdatos primero")
        path = zips[0]
        m = re.search(r"(\d{4})", path.name)
        year = int(m.group(1)) if m else None
    if not year and edition.isdigit():
        year = int(edition)
    if not year:
        raise ValueError("ENR_YEAR_UNKNOWN")
    return path, int(year), str(published_at) if published_at else None


def package_indicator_nacimientos(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    cve = cve_ent_from_profile(profile)
    try:
        zip_path, data_year, published_at = _resolve_zip_and_year(profile)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "missing_downloads",
            "message": str(exc),
        }

    edition = str(data_year)
    package_id = f"{PACKAGE_PREFIX}-{edition}"
    pkg_dir = packages_root() / package_id
    mold_mun_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_nat_name = f"molde_{TEMPLATE_ID_NACIONAL}.xlsx"
    mold_mun_path = pkg_dir / mold_mun_name
    mold_nat_path = pkg_dir / mold_nat_name
    manifest_path = pkg_dir / "manifest.json"

    if (
        mold_mun_path.is_file()
        and mold_nat_path.is_file()
        and manifest_path.is_file()
        and not force
    ):
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    member, dbf_bytes, ent_f, mun_f = find_resid_dbf_in_zip(zip_path)
    agg = aggregate_residencia(dbf_bytes, ent_field=ent_f, mun_field=mun_f)
    mun_rows = build_municipal_rows(agg, cve_ent=cve)
    nat_rows = build_nacional_rows(agg)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_mun_path.write_bytes(write_molde_municipal_xlsx(mun_rows))
    mold_nat_path.write_bytes(write_molde_nacional_xlsx(nat_rows))

    manifest = {
        "package_id": package_id,
        "kind": "indicator_nacimientos",
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": edition,
        "data_year": data_year,
        "published_at": published_at,
        "cve_ent": cve,
        "rows_municipal": len([r for r in mun_rows if str(r.get("cve_mun") or "").isdigit()]),
        "rows_nacional": len([r for r in nat_rows if str(r.get("ent") or "").isdigit()]),
        "mold_file": mold_mun_name,
        "mold_file_nacional": mold_nat_name,
        "zip_path": str(zip_path),
        "dbf_member": member,
        "ent_field": ent_f,
        "mun_field": mun_f,
        "n_pais": agg.get("n_pais"),
        "n_ent": int((agg.get("by_ent") or {}).get(cve) or 0),
        "rows_total": agg.get("rows_total"),
        "rows_skipped": agg.get("rows_skipped"),
        "note": (
            "Agregación por residencia habitual de la madre "
            "(Ent_resid / Mun_resid). Columnas estables: por_naci_mun / naci / por_naci_ent."
        ),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": edition,
        "data_year": data_year,
        "published_at": published_at,
        "rows": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
    }
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
        "rows": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "package": {
            "package_id": package_id,
            "path": str(pkg_dir),
            "package_dir": str(pkg_dir),
            "mold_path": str(mold_mun_path),
            "mold_path_nacional": str(mold_nat_path),
            "rows": manifest["rows_municipal"],
            "rows_nacional": manifest["rows_nacional"],
            "edition": edition,
            "data_year": data_year,
            "template_id": TEMPLATE_ID,
            "template_id_nacional": TEMPLATE_ID_NACIONAL,
        },
        "message": (
            f"Moldes ENR {edition}: mun={manifest['rows_municipal']} "
            f"nat={manifest['rows_nacional']} (n_pais={agg.get('n_pais')})."
        ),
        "manifest": manifest,
    }
