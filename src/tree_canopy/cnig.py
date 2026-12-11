"""CNIG PNOA LiDAR (LIDA3) rate-limited tile acquisition and header validation."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

CNIG_DOWNLOAD_URL = "https://centrodedescargas.cnig.es/CentroDescargas/descargaDir"
CNIG_LICENSE_CODE = "15"
SAFE_TILE_ID_RE = re.compile(r"^[0-9]{1,12}$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.(laz|las)$")


@dataclass(frozen=True)
class LasHeaderSummary:
    version_major: int
    version_minor: int
    point_format: int
    is_compressed: bool
    point_count: int
    min_x: float
    max_x: float
    min_y: float
    max_y: float
    min_z: float
    max_z: float


@dataclass(frozen=True)
class TileManifestEntry:
    secuencial_desc_dir: str
    filename: str
    tile_key: str | None = None


def parse_cnig_manifest_csv(csv_path: Path) -> list[TileManifestEntry]:
    """Parse a CNIG LIDA3 exported CSV manifest into validated tile entries."""
    entries: list[TileManifestEntry] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV manifest: {csv_path}")

        field_map = {name.strip().lower(): name for name in reader.fieldnames}
        id_col = next(
            (
                field_map[k]
                for k in ("secuencialdescdir", "secuencial_desc_dir", "id", "cod_descarga")
                if k in field_map
            ),
            None,
        )
        name_col = next(
            (
                field_map[k]
                for k in ("filename", "nombre", "fichero", "archivo", "file")
                if k in field_map
            ),
            None,
        )
        if not id_col or not name_col:
            raise ValueError(
                f"Manifest {csv_path} must contain ID and filename columns; found {reader.fieldnames}"
            )

        for row in reader:
            seq_id = (row.get(id_col) or "").strip()
            filename = Path((row.get(name_col) or "").strip()).name
            if not SAFE_TILE_ID_RE.match(seq_id):
                raise ValueError(f"Invalid secuencialDescDir value: {seq_id!r}")
            if not SAFE_FILENAME_RE.match(filename):
                raise ValueError(f"Invalid LAZ/LAS filename in manifest: {filename!r}")
            tile_match = re.search(r"(\d{3}-\d{4})", filename)
            entries.append(
                TileManifestEntry(
                    secuencial_desc_dir=seq_id,
                    filename=filename,
                    tile_key=tile_match.group(1) if tile_match else None,
                )
            )
    return entries


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_las14_header(
    path: Path,
    *,
    expected_version: tuple[int, int] = (1, 4),
    expected_point_format: int = 8,
    expected_bounds_xy: tuple[float, float, float, float] | None = None,
) -> LasHeaderSummary:
    """Validate binary LAS/LAZ header before passing file to native C++ parsers."""
    size = path.stat().st_size
    if size < 375:
        raise ValueError(f"{path.name}: file too small ({size} bytes) to be a valid LAS 1.4 file")

    with path.open("rb") as fh:
        header = fh.read(375)

    if header[0:4] != b"LASF":
        raise ValueError(f"{path.name}: invalid LASF signature ({header[0:4]!r})")

    ver_major, ver_minor = struct.unpack_from("<BB", header, 24)
    raw_pdrf = struct.unpack_from("<B", header, 104)[0]
    is_compressed = bool(raw_pdrf & 0x80)
    point_format = raw_pdrf & 0x3F
    legacy_count = struct.unpack_from("<I", header, 107)[0]
    max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<6d", header, 179)
    ext_count = struct.unpack_from("<Q", header, 247)[0] if (ver_major, ver_minor) >= (1, 4) else 0
    point_count = ext_count or legacy_count

    if (ver_major, ver_minor) != expected_version:
        raise ValueError(
            f"{path.name}: expected LAS {expected_version[0]}.{expected_version[1]}, "
            f"got {ver_major}.{ver_minor}"
        )
    if point_format != expected_point_format:
        raise ValueError(
            f"{path.name}: expected Point Data Record Format {expected_point_format}, "
            f"got {point_format}"
        )
    if point_count <= 0:
        raise ValueError(f"{path.name}: zero point count in header")
    if min_x >= max_x or min_y >= max_y:
        raise ValueError(f"{path.name}: degenerate XY bounds ({min_x}, {min_y})..({max_x}, {max_y})")

    if expected_bounds_xy is not None:
        bx_min, by_min, bx_max, by_max = expected_bounds_xy
        if max_x < bx_min or min_x > bx_max or max_y < by_min or min_y > by_max:
            raise ValueError(
                f"{path.name}: tile bounds ({min_x:.1f},{min_y:.1f})-({max_x:.1f},{max_y:.1f}) "
                f"outside expected region {expected_bounds_xy}"
            )

    return LasHeaderSummary(
        version_major=ver_major,
        version_minor=ver_minor,
        point_format=point_format,
        is_compressed=is_compressed,
        point_count=point_count,
        min_x=min_x,
        max_x=max_x,
        min_y=min_y,
        max_y=max_y,
        min_z=min_z,
        max_z=max_z,
    )


@retry(
    retry=retry_if_exception_type((httpx.TransportError, httpx.TimeoutException)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=2, max=20),
    reraise=True,
)
def _fetch_tile_stream(
    client: httpx.Client,
    seq_id: str,
    dest_tmp: Path,
    max_bytes: int,
) -> int:
    payload = {
        "secuencialDescDir": seq_id,
        "aceptCodsLicsDD_0": CNIG_LICENSE_CODE,
    }
    total = 0
    with client.stream("POST", CNIG_DOWNLOAD_URL, data=payload, timeout=180.0) as resp:
        resp.raise_for_status()
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/html" in ctype:
            raise ValueError(
                f"CNIG returned HTML instead of LAZ binary for secuencialDescDir={seq_id}"
            )
        content_length = resp.headers.get("content-length")
        if content_length and int(content_length) > max_bytes:
            raise ValueError(
                f"CNIG tile {seq_id} exceeds max_bytes ({content_length} > {max_bytes})"
            )
        with dest_tmp.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"CNIG tile {seq_id} exceeded max_bytes limit ({max_bytes})")
                fh.write(chunk)
    return total


def download_cnig_tiles(
    entries: Iterable[TileManifestEntry],
    dest_dir: Path,
    *,
    min_delay_s: float = 1.5,
    max_bytes: int = 512 * 1024 * 1024,
    only_tile_keys: set[str] | None = None,
) -> list[dict]:
    """Download, rate-limit, hash, and LAS 1.4 Format 8-validate CNIG LIDA3 tiles."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    receipts: list[dict] = []
    last_req = 0.0

    with httpx.Client(
        follow_redirects=True,
        headers={"User-Agent": "tree-canopy-spain/0.1 (research; respectful rate-limit)"},
    ) as client:
        for entry in entries:
            if only_tile_keys and entry.tile_key not in only_tile_keys:
                continue

            target = dest_dir / entry.filename
            if target.exists():
                header = validate_las14_header(target)
                receipts.append(
                    {
                        "filename": entry.filename,
                        "secuencialDescDir": entry.secuencial_desc_dir,
                        "tile_key": entry.tile_key,
                        "status": "cached",
                        "sha256": sha256_file(target),
                        "header": asdict(header),
                    }
                )
                continue

            elapsed = time.monotonic() - last_req
            if last_req > 0 and elapsed < min_delay_s:
                time.sleep(min_delay_s - elapsed)

            tmp = target.with_suffix(target.suffix + ".part")
            try:
                last_req = time.monotonic()
                nbytes = _fetch_tile_stream(
                    client, entry.secuencial_desc_dir, tmp, max_bytes=max_bytes
                )
                header = validate_las14_header(tmp)
                digest = sha256_file(tmp)
                tmp.replace(target)
            except Exception:
                if tmp.exists():
                    tmp.unlink()
                raise

            receipts.append(
                {
                    "filename": entry.filename,
                    "secuencialDescDir": entry.secuencial_desc_dir,
                    "tile_key": entry.tile_key,
                    "status": "downloaded",
                    "bytes": nbytes,
                    "sha256": digest,
                    "header": asdict(header),
                }
            )

    manifest_out = dest_dir / "verified_tiles.json"
    manifest_out.write_text(json.dumps(receipts, indent=2), encoding="utf-8")
    return receipts
