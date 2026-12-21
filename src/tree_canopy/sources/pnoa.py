"""PNOA LiDAR tile resolution + download. The ONLY module that knows about CNIG.

Findings (logs/330300-agent-v2.log, not re-probed): the CNIG Centro de Descargas has no public
programmatic search. Its download form is guarded (honeypot field + ``nav_signature`` human check),
and this adapter deliberately does NOT try to bypass that. The supported route is:

  1. ``required_tile_keys`` computes, from the city footprint, which tiles are needed (pure geometry);
  2. the owner exports the CNIG "descarga múltiple" list / results CSV for those keys once per
     municipality and drops it at ``data/raw/pnoa/<slug>/manifest.csv`` (or sets pnoa_manifest_url);
  3. ``resolve`` matches manifest rows to needed keys and reports any key still missing;
  4. ``download`` fetches rows that carry a direct ``url`` (rate-limited, SHA-256, LAS 1.4
     validation, receipts ledger). Files placed by hand in the same folder are validated + adopted.
"""

from __future__ import annotations

import csv
import hashlib
import math
import re
import struct
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
from pyproj import Transformer
from shapely.geometry import box
from shapely.ops import transform as shp_transform

from ..config import CityConfig
from ..receipts import Receipts

SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.(laz|las)$", re.IGNORECASE)  # CyL/Asturias CNIG names are *.LAZ
KEY_RE = re.compile(r"(\d{3,4})-(\d{4})")


def laz_files(folder: Path) -> list[Path]:
    """All .laz/.las files in folder, case-insensitive (CNIG 3ª cobertura names are *.LAZ)."""
    try:
        return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".laz", ".las"))
    except FileNotFoundError:
        return []
DOWNLOAD_CAP_GB = 150.0


class ManualExportRequired(RuntimeError):
    """Raised when tile download ids cannot be obtained programmatically."""


@dataclass(frozen=True)
class TileEntry:
    key: str
    filename: str
    url: str | None = None


def tile_key(x: float, y: float, size_m: int) -> str:
    return f"{int(x // size_m * size_m // 1000)}-{int(y // size_m * size_m // 1000)}"


def required_tile_keys(cfg: CityConfig, footprint=None) -> list[str]:
    """Tile keys (lower-left km, ``EEE-NNNN``) intersecting the footprint (+halo), else the bbox."""
    size = cfg.pnoa_tile_size_m
    if cfg.pnoa_tile_keys:
        return sorted(cfg.pnoa_tile_keys)
    if footprint is None:
        tr = Transformer.from_crs(4326, cfg.epsg, always_xy=True)
        footprint = shp_transform(tr.transform, box(*cfg.bbox_wgs84))
    fp = footprint.buffer(cfg.tuning.halo_m)
    x0, y0, x1, y1 = fp.bounds
    keys = []
    for x in range(int(x0 // size * size), int(math.ceil(x1)), size):
        for y in range(int(y0 // size * size), int(math.ceil(y1)), size):
            if fp.intersects(box(x, y, x + size, y + size)):
                keys.append(tile_key(x, y, size))
    return sorted(keys)


def parse_manifest(path: Path) -> list[TileEntry]:
    """Parse a CNIG export. Accepts a CSV (any of url/enlace + filename/nombre columns) or a plain
    text list of URLs (one per line, the 'descarga múltiple' format)."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    entries: list[TileEntry] = []
    if not text.lstrip().startswith(("http", "ftp")) and ("," in text.splitlines()[0] or ";" in text.splitlines()[0]):
        delim = ";" if text.splitlines()[0].count(";") > text.splitlines()[0].count(",") else ","
        rdr = csv.DictReader(text.splitlines(), delimiter=delim)
        cols = {c.strip().lower(): c for c in (rdr.fieldnames or [])}
        name_c = next((cols[k] for k in ("filename", "nombre", "fichero", "archivo", "file", "nombre fichero") if k in cols), None)
        url_c = next((cols[k] for k in ("url", "enlace", "link", "descarga") if k in cols), None)
        if not name_c and not url_c:
            raise ValueError(f"{path}: need a filename/nombre or url/enlace column, found {rdr.fieldnames}")
        for row in rdr:
            url = (row.get(url_c) or "").strip() if url_c else ""
            name = Path((row.get(name_c) or url).strip().split("?")[0]).name if (name_c or url) else ""
            entries.append(_entry(name, url or None))
    else:
        for line in text.splitlines():
            line = line.strip()
            if line:
                entries.append(_entry(Path(line.split("?")[0]).name, line))
    return [e for e in entries if e is not None]


def _entry(name: str, url: str | None) -> TileEntry | None:
    m = KEY_RE.search(name)
    if not m or not SAFE_NAME.match(name):
        return None
    return TileEntry(key=f"{m.group(1)}-{m.group(2)}", filename=name, url=url)


def manifest_path(cfg: CityConfig) -> Path:
    return cfg.paths.raw_pnoa / "manifest.csv"


def manual_export_instructions(cfg: CityConfig, keys: list[str]) -> str:
    return (
        f"PNOA tile download ids for {cfg.display_name} cannot be resolved programmatically "
        f"(CNIG form is bot-guarded). Needed: {len(keys)} tiles of {cfg.pnoa_coverage} "
        f"({keys[0]} … {keys[-1]}). In https://centrodedescargas.cnig.es → LiDAR → "
        f"{cfg.pnoa_coverage}, select the tiles (or the municipality), use 'Descarga múltiple' / "
        f"export the list, and save it as {manifest_path(cfg)}. The list is cached once per "
        "municipality; reruns never need it again."
    )


def resolve(cfg: CityConfig, footprint=None) -> dict:
    """Match needed tile keys to the manifest. Returns {needed, entries, missing, est_gb}."""
    keys = required_tile_keys(cfg, footprint)
    est_gb = len(keys) * cfg.pnoa_est_tile_mb / 1024
    mp = manifest_path(cfg)
    if cfg.pnoa_manifest_url and not mp.exists():
        r = httpx.get(cfg.pnoa_manifest_url, follow_redirects=True, timeout=60)
        r.raise_for_status()
        mp.write_text(r.text, encoding="utf-8")
    have_local = {m.group(0) for f in laz_files(cfg.paths.raw_pnoa) if (m := KEY_RE.search(f.name))}
    entries: dict[str, TileEntry] = {}
    if mp.exists():
        for e in parse_manifest(mp):
            if e.key in keys:
                entries[e.key] = e
    for f in laz_files(cfg.paths.raw_pnoa):
        m = KEY_RE.search(f.name)
        if m and m.group(0) in keys and m.group(0) not in entries:
            entries[m.group(0)] = TileEntry(m.group(0), f.name, None)
    missing = [k for k in keys if k not in entries]
    return {"needed": keys, "entries": [asdict(e) for e in entries.values()], "missing": missing,
            "est_gb": round(est_gb, 1), "local_files": len(have_local), "manifest": str(mp) if mp.exists() else None}


# ---------------------------------------------------------------- download + validation

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for ch in iter(lambda: fh.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def validate_las14(path: Path, expect_point_format: int | None = None) -> dict:
    """Header-only validation (no native parser): LASF, version 1.4, nonzero points, sane bounds."""
    if path.stat().st_size < 375:
        raise ValueError(f"{path.name}: too small to be LAS 1.4")
    with path.open("rb") as fh:
        h = fh.read(375)
    if h[:4] != b"LASF":
        raise ValueError(f"{path.name}: not a LAS/LAZ file (signature {h[:4]!r})")
    ver = struct.unpack_from("<BB", h, 24)
    pdrf = struct.unpack_from("<B", h, 104)[0]
    fmt = pdrf & 0x3F
    legacy = struct.unpack_from("<I", h, 107)[0]
    mx, mnx, my, mny, mz, mnz = struct.unpack_from("<6d", h, 179)
    n = struct.unpack_from("<Q", h, 247)[0] if ver >= (1, 4) else legacy
    n = n or legacy
    if ver != (1, 4):
        raise ValueError(f"{path.name}: expected LAS 1.4, got {ver[0]}.{ver[1]}")
    if expect_point_format is not None and fmt != expect_point_format:
        raise ValueError(f"{path.name}: expected point format {expect_point_format}, got {fmt}")
    if n <= 0 or mnx >= mx or mny >= my:
        raise ValueError(f"{path.name}: empty or degenerate header (points={n})")
    return dict(version=f"{ver[0]}.{ver[1]}", point_format=fmt, compressed=bool(pdrf & 0x80),
                points=n, bounds=[mnx, mny, mx, my], zmin=mnz, zmax=mz)


def download(cfg: CityConfig, resolved: dict, min_delay_s: float = 1.5, force_keys: set[str] | None = None,
             max_tile_bytes: int = 1 << 30) -> list[dict]:
    """Fetch/adopt every resolved tile. Idempotent via receipts; ``force_keys`` re-fetches only those."""
    if resolved["est_gb"] > DOWNLOAD_CAP_GB:
        raise RuntimeError(f"Projected PNOA volume {resolved['est_gb']} GB exceeds the {DOWNLOAD_CAP_GB} GB cap — stop and report")
    d = cfg.paths.raw_pnoa
    led = Receipts(d / "receipts.jsonl")
    out, last = [], 0.0
    for e in resolved["entries"]:
        key, name, url = e["key"], e["filename"], e["url"]
        target = d / name
        if force_keys and key in force_keys:
            led.forget(key)
        if led.done(key) and target.exists():
            out.append({"key": key, "status": "cached"})
            continue
        if not target.exists():
            if not url:
                out.append({"key": key, "status": "needs_manual_file", "filename": name})
                continue
            wait = min_delay_s - (time.monotonic() - last)
            if last and wait > 0:
                time.sleep(wait)
            tmp = target.with_suffix(target.suffix + ".part")
            last = time.monotonic()
            with httpx.stream("GET", url, follow_redirects=True, timeout=300) as r:
                r.raise_for_status()
                if "text/html" in r.headers.get("content-type", "").lower():
                    raise ManualExportRequired(f"{url} returned HTML (guarded download); fetch the file by hand into {d}")
                total = 0
                with tmp.open("wb") as fh:
                    for ch in r.iter_bytes(1 << 18):
                        total += len(ch)
                        if total > max_tile_bytes:
                            raise ValueError(f"{name} exceeds {max_tile_bytes} bytes")
                        fh.write(ch)
            tmp.replace(target)
        try:
            hdr = validate_las14(target)
        except ValueError as exc:
            led.record(key, status="invalid", error=str(exc))
            out.append({"key": key, "status": "invalid", "error": str(exc)})
            continue
        led.record(key, filename=name, bytes=target.stat().st_size, sha256=sha256_file(target), header=hdr)
        out.append({"key": key, "status": "ok"})
    return out
