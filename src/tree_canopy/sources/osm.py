"""OSM adapter: Geofabrik extract (downloaded once, refreshed only if stale) re-clipped per city."""

from __future__ import annotations

import time
from pathlib import Path

import geopandas as gpd
import httpx
import pyogrio
from shapely.geometry import box

from ..config import CityConfig
from ..receipts import Receipts

MAX_AGE_DAYS = 30

# Generic OSM semantics (not city-specific). Foot network excludes motorways and private access.
_GREEN_WHERE = (  # parks and recreation land only; forest/wood/scrub/heath/grass/garden are NOT public parks
    "leisure IN ('park','playground','recreation_ground','common','dog_park','nature_reserve')"
    " OR landuse IN ('recreation_ground','village_green')"
)
_WATER_WHERE = "natural IN ('water','bay','coastline') OR landuse = 'basin' OR other_tags LIKE '%\"water\"=>%'"
_PATHS_WHERE = (
    "highway IS NOT NULL AND highway NOT IN ('motorway','motorway_link','trunk','trunk_link',"
    "'proposed','construction','raceway','bus_guideway')"
)


def extract_path(cfg: CityConfig) -> Path:
    return cfg.paths.raw_osm / Path(cfg.osm_extract_url).name


def ensure_extract(cfg: CityConfig, force: bool = False) -> Path:
    p = extract_path(cfg)
    led = Receipts(cfg.paths.raw_osm / "receipts.jsonl")
    if p.exists() and not force:
        age_d = (time.time() - p.stat().st_mtime) / 86400
        if age_d <= MAX_AGE_DAYS or led.get(p.name) is None:
            if led.get(p.name) is None:
                led.record(p.name, source="pre-staged", bytes=p.stat().st_size)
            return p
    with httpx.stream("GET", cfg.osm_extract_url, follow_redirects=True, timeout=600) as r:
        r.raise_for_status()
        tmp = p.with_suffix(".part")
        with tmp.open("wb") as fh:
            for ch in r.iter_bytes(1 << 20):
                fh.write(ch)
        tmp.replace(p)
    led.record(p.name, source=cfg.osm_extract_url, bytes=p.stat().st_size)
    return p


def _read(p: Path, layer: str, where: str | None, bbox) -> gpd.GeoDataFrame:
    return gpd.read_file(p, layer=layer, engine="pyogrio", where=where, bbox=bbox)


def clip_osm(cfg: CityConfig, force: bool = False) -> dict[str, Path]:
    """Write interim/<slug>/osm_<category>.parquet for each configured category (EPSG = city CRS)."""
    pbf = ensure_extract(cfg)
    led = Receipts(cfg.paths.interim / "osm_receipts.jsonl")
    bbox = tuple(cfg.bbox_wgs84)
    out: dict[str, Path] = {}
    for cat in cfg.osm_clip_categories:
        dest = cfg.paths.interim / f"osm_{cat}.parquet"
        out[cat] = dest
        if dest.exists() and led.done(cat) and not force:
            continue
        if cat == "green":
            g = _read(pbf, "multipolygons", _GREEN_WHERE, bbox)
        elif cat == "water":
            g = _read(pbf, "multipolygons", _WATER_WHERE, bbox)
        elif cat == "paths":
            g = _read(pbf, "lines", _PATHS_WHERE, bbox)
        else:
            raise ValueError(f"unknown osm_clip_categories entry {cat!r} (green|water|paths)")
        g = g.to_crs(cfg.epsg)
        g.to_parquet(dest)
        led.record(cat, rows=len(g), pbf=pbf.name)
    return out


def read_admin_raw(cfg: CityConfig) -> gpd.GeoDataFrame:
    """All boundary=administrative / place polygons intersecting the bbox, in the city CRS."""
    pbf = ensure_extract(cfg)
    where = ("boundary='administrative' OR place IN ('suburb','neighbourhood','quarter')")
    return _read(pbf, "multipolygons", where, tuple(cfg.bbox_wgs84)).to_crs(cfg.epsg)


def bbox_polygon(cfg: CityConfig):
    return gpd.GeoSeries([box(*cfg.bbox_wgs84)], crs=4326).to_crs(cfg.epsg).iloc[0]


__all__ = ["ensure_extract", "clip_osm", "read_admin_raw", "bbox_polygon", "pyogrio"]
