"""Canopy source adapters: a city's canopy input WITHOUT raw LiDAR (feeds rule 30 only).

``canopy_source`` in the city config selects the adapter:

  meta1m      Meta/WRI Global Canopy Height, 1.19 m Web-Mercator, AWS Open Data (bucket ``dataforgood-fb-data``).
              Anonymous HTTPS. Height in whole metres (uint8), 0 = no canopy; cover = height >= min_tree_height_m.
  tcd         Copernicus HRL Tree Cover Density 10 m (percent). STAC search is anonymous, the asset is not:
              needs CDSE S3 keys in CDSE_S3_ACCESS_KEY / CDSE_S3_SECRET_KEY -> ``CredentialsRequired`` otherwise.
  mdsnv       PNOA MDSnV2,5 normalised vegetation height (CNIG). No direct file URL is reachable from outside:
              ``list_mdsnv_page`` parses the product page; the owner drops the GeoTIFFs into
              ``data/raw/canopy/<slug>/mdsnv/`` and they are adopted.
  worldcover  ESA WorldCover 10 m, AWS Open Data, anonymous. Class 10 'Tree cover' only: a MASK, so the cover
              fraction it yields is binary per 10 m pixel and is flagged ``mask_only`` in the receipt.
  chm         Own LiDAR CHM (``tree-canopy chm``); this adapter does nothing, rule 30 reads the CHM tiles.

``build`` turns any of them into the same city-CRS product: ``canopy_grids.npz`` holding canopy m2 and LAND m2
per ``canopy_grid_m`` cell. Land = valid raster pixels inside the OSM land polygon (coastline) minus OSM inland
water, so open sea / reservoirs never dilute the percentage.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import time
from pathlib import Path

import httpx
import numpy as np
from pyproj import Transformer

from ..config import CityConfig
from ..receipts import Receipts

META_BASE = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float"
WORLDCOVER_BASE = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
STAC_SEARCH = "https://stac.dataspace.copernicus.eu/v1/search"
TCD_COLLECTION = "clms_vlcc_tree-cover-density_europe_10m_yearly_v1"
CNIG_BASE = "https://centrodedescargas.cnig.es/CentroDescargas"
CNIG_MDSNV_PAGE = f"{CNIG_BASE}/modelo-digital-superficies-vegetacion-segunda-cobertura"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"
NEAR_M = 6000.0  # dwellings further than this from the config bbox are exclaves, reported as outside the canopy extent
PAD_M = 700.0  # city bbox + disc radius (500 m) + margin, so edge dwellings see their whole disc

SOURCES = ("meta1m", "tcd", "mdsnv", "worldcover", "chm")


class CredentialsRequired(RuntimeError):
    """The chosen canopy source needs an account the pipeline does not have."""


class ManualFileRequired(RuntimeError):
    """The chosen canopy source has no programmatic download; the message says exactly what to place where."""


# ----------------------------------------------------------------------------------------------- paths / geometry
def raw_dir(cfg: CityConfig) -> Path:
    d = cfg.paths.root / "data" / "raw" / "canopy" / cfg.slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def grids_path(cfg: CityConfig) -> Path:
    return cfg.paths.interim / "canopy" / f"canopy_grids_{cfg.canopy_source}.npz"


def padded_bbox(cfg: CityConfig, crs: int | str, pad_m: float = PAD_M) -> tuple[float, float, float, float]:
    """City bbox (+pad) expressed in ``crs`` (bbox corners densified so projected bounds are not under-estimated)."""
    w, s, e, n = cfg.bbox_wgs84
    to_utm = Transformer.from_crs(4326, cfg.epsg, always_xy=True)
    x0, y0 = to_utm.transform(w, s)
    x1, y1 = to_utm.transform(e, n)
    x0, y0, x1, y1 = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    fp = cfg.paths.interim / "dwellings.parquet"  # municipalities spill past the config bbox: extend over staged dwellings
    if fp.exists():
        import pandas as pd
        d = pd.read_parquet(fp, columns=["x", "y"])
        d = d[(d.x > x0 - NEAR_M) & (d.x < x1 + NEAR_M) & (d.y > y0 - NEAR_M) & (d.y < y1 + NEAR_M)]  # exclaves (Cabrera) stay out
        if len(d):
            x0, y0, x1, y1 = min(x0, d.x.min()), min(y0, d.y.min()), max(x1, d.x.max()), max(y1, d.y.max())
    x0, y0, x1, y1 = x0 - pad_m, y0 - pad_m, x1 + pad_m, y1 + pad_m
    back = Transformer.from_crs(cfg.epsg, crs, always_xy=True)
    xs = np.linspace(x0, x1, 9)
    ys = np.linspace(y0, y1, 9)
    px = [back.transform(x, y) for x in (x0, x1) for y in ys] + [back.transform(x, y) for y in (y0, y1) for x in xs]
    return min(p[0] for p in px), min(p[1] for p in px), max(p[0] for p in px), max(p[1] for p in px)


def quadkeys(cfg: CityConfig, z: int = 9) -> list[str]:
    """Zoom-9 Bing quadkeys intersecting the padded city bbox (Meta CHM tiling)."""
    w, s, e, n = padded_bbox(cfg, 4326)
    out = set()

    def xy(lon, lat):
        x = int((lon + 180) / 360 * 2 ** z)
        r = math.radians(lat)
        y = int((1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * 2 ** z)
        return x, y

    xa, yb = xy(w, s)
    xb, ya = xy(e, n)
    for x in range(xa, xb + 1):
        for y in range(ya, yb + 1):
            k = ""
            for i in range(z, 0, -1):
                m = 1 << (i - 1)
                k += str((1 if x & m else 0) + (2 if y & m else 0))
            out.add(k)
    return sorted(out)


# ------------------------------------------------------------------------------------------------- download helper
def _download(url: str, dest: Path, led: Receipts, key: str, headers: dict | None = None, force: bool = False,
              rate_s: float = 0.5) -> dict:
    """Idempotent HTTP download: .part file, SHA-256, size check against Content-Length, receipt."""
    if not force and led.done(key) and dest.exists() and dest.stat().st_size == led.get(key)["bytes"]:
        return led.get(key)
    time.sleep(rate_s)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(60, read=300)) as r:
        r.raise_for_status()
        want = int(r.headers.get("content-length", -1))
        with tmp.open("wb") as fh:
            for ch in r.iter_bytes(1 << 20):
                fh.write(ch)
                h.update(ch)
    size = tmp.stat().st_size
    if want >= 0 and size != want:
        tmp.unlink()
        raise IOError(f"{url}: got {size} bytes, expected {want}")
    tmp.replace(dest)
    return led.record(key, url=url, bytes=size, sha256=h.hexdigest())


# ------------------------------------------------------------------------------------------------------- fetchers
def fetch_meta1m(cfg: CityConfig, force: bool = False) -> list[Path]:
    led = Receipts(raw_dir(cfg) / "receipts.jsonl")
    out = []
    for k in quadkeys(cfg):
        p = raw_dir(cfg) / f"meta1m_{k}.tif"
        _download(f"{META_BASE}/chm/{k}.tif", p, led, f"meta1m_{k}", force=force)
        out.append(p)
    return out


def worldcover_tile_names(cfg: CityConfig) -> list[str]:
    w, s, e, n = padded_bbox(cfg, 4326)
    names = []
    for la in range(int(math.floor(s / 3) * 3), int(math.floor(n / 3) * 3) + 1, 3):
        for lo in range(int(math.floor(w / 3) * 3), int(math.floor(e / 3) * 3) + 1, 3):
            names.append(f"ESA_WorldCover_10m_2021_v200_{'N' if la >= 0 else 'S'}{abs(la):02d}"
                         f"{'E' if lo >= 0 else 'W'}{abs(lo):03d}_Map.tif")
    return names


def fetch_worldcover(cfg: CityConfig, force: bool = False) -> list[Path]:
    led = Receipts(raw_dir(cfg) / "receipts.jsonl")
    out = []
    for nme in worldcover_tile_names(cfg):
        p = raw_dir(cfg) / nme
        _download(f"{WORLDCOVER_BASE}/{nme}", p, led, nme, force=force)
        out.append(p)
    return out


def tcd_stac_items(cfg: CityConfig, year: int = 2024) -> list[dict]:
    """Anonymous STAC search -> items whose bbox hits the city (works without credentials)."""
    w, s, e, n = padded_bbox(cfg, 4326)
    r = httpx.get(STAC_SEARCH, params={"collections": TCD_COLLECTION, "bbox": f"{w},{s},{e},{n}", "limit": 20},
                  timeout=60, headers={"User-Agent": UA})
    r.raise_for_status()
    feats = r.json().get("features", [])
    sel = [f for f in feats if f"S{year}" in f["id"]] or feats
    return sel


def fetch_tcd(cfg: CityConfig, force: bool = False) -> list[Path]:
    ak, sk = os.environ.get("CDSE_S3_ACCESS_KEY"), os.environ.get("CDSE_S3_SECRET_KEY")
    items = tcd_stac_items(cfg)
    if not items:
        raise RuntimeError(f"STAC returned no {TCD_COLLECTION} item for {cfg.slug}")
    if not (ak and sk):
        ids = ", ".join(i["id"] for i in items)
        raise CredentialsRequired(
            f"canopy_source=tcd needs Copernicus Data Space S3 keys (found STAC item(s): {ids}). Create keys at "
            "https://eodata-s3keysmanager.dataspace.copernicus.eu/ and export CDSE_S3_ACCESS_KEY / CDSE_S3_SECRET_KEY, "
            "or set canopy_source: meta1m (anonymous).")
    import boto3  # optional dependency, only for this credentialed route
    led = Receipts(raw_dir(cfg) / "receipts.jsonl")
    out = []
    sess = boto3.Session(aws_access_key_id=ak, aws_secret_access_key=sk)
    for it in items:
        asset = next((a for a in it["assets"].values() if str(a.get("href", "")).startswith("s3://")
                      and str(a["href"]).lower().endswith(".tif")), None)
        if asset is None:
            raise RuntimeError(f"STAC item {it['id']} has no s3 .tif asset")
        p = raw_dir(cfg) / f"tcd_{it['id']}.tif"
        if not (led.done(p.name) and p.exists()):
            s3 = sess.client("s3", endpoint_url="https://eodata.dataspace.copernicus.eu")
            bucket, _, key = asset["href"][5:].partition("/")
            s3.download_file(bucket, key, str(p))
            led.record(p.name, url=asset["href"], bytes=p.stat().st_size, sha256=_sha(p))
        out.append(p)
    return out


def list_mdsnv_page(html: str) -> list[dict]:
    """Parse the CNIG MDSnV product page: file name, year, format and the ``detalleArchivo?sec=`` link per row."""
    rows = []
    for tr in re.split(r"<tr[^>]*class=\"fontSize08em row100\"", html)[1:]:
        m = re.search(r"(NDSM-VEGETACION-H(\d+)-(\d{4})-COB(\d)\.TIF)", tr)
        if not m:
            continue
        sec = re.search(r"detalleArchivo\?sec=(\d+)", tr)
        fmt = re.search(r'data-th="Formato".*?>([A-Za-z]{2,6})</div></td>', tr, re.S)
        yr = re.search(r'data-th="Fecha".*?>(\d{4})</div>', tr, re.S)
        rows.append({"file": m.group(1), "huso": int(m.group(2)), "sheet": m.group(3), "cob": int(m.group(4)),
                     "year": int(yr.group(1)) if yr else None, "format": fmt.group(1) if fmt else None,
                     "detail_url": f"{CNIG_BASE}/detalleArchivo?sec={sec.group(1)}" if sec else None})
    return rows


def fetch_mdsnv(cfg: CityConfig, force: bool = False) -> list[Path]:
    d = raw_dir(cfg) / "mdsnv"
    d.mkdir(exist_ok=True)
    have = sorted(d.glob("NDSM-VEGETACION-*.TIF")) + sorted(d.glob("NDSM-VEGETACION-*.tif"))
    if have:
        led = Receipts(d / "receipts.jsonl")
        for p in have:
            if not led.done(p.name):
                led.record(p.name, source="manual", bytes=p.stat().st_size, sha256=_sha(p))
        return have
    raise ManualFileRequired(
        f"canopy_source=mdsnv: no direct CNIG file URL exists. Open {CNIG_MDSNV_PAGE}, find the NDSM-VEGETACION-H<huso>-"
        f"<MTN50 sheet>-COB2.TIF files covering {cfg.display_name} (bbox {cfg.bbox_wgs84}), download them, and place "
        f"them in {d}. Then rerun `tree-canopy canopy --city {cfg.slug}`.")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for ch in iter(lambda: fh.read(1 << 22), b""):
            h.update(ch)
    return h.hexdigest()


FETCHERS = {"meta1m": fetch_meta1m, "tcd": fetch_tcd, "mdsnv": fetch_mdsnv, "worldcover": fetch_worldcover}


# --------------------------------------------------------------------------------------- land mask (coast + water)
def land_polygons(cfg: CityConfig):
    """OSM coastline -> land polygons (cached), minus inland water. Pure OSM, no extra download."""
    import geopandas as gpd
    from shapely.geometry import box
    from shapely.ops import polygonize, unary_union

    from . import osm
    cache = cfg.paths.interim / "canopy" / "osm_land.parquet"
    if cache.exists():
        return gpd.read_parquet(cache).geometry.iloc[0]
    pbf = osm.ensure_extract(cfg)
    w, s, e, n = padded_bbox(cfg, 4326, pad_m=5000)
    lines = gpd.read_file(pbf, layer="lines", engine="pyogrio", bbox=(w, s, e, n),
                          where="other_tags LIKE '%\"natural\"=>\"coastline\"%'")
    if not len(lines):
        land = box(w, s, e, n)  # inland city: everything is land
        coast = False
    else:
        # coastline ways are directional with land on the left; clipped by bbox they are open, so close them with the
        # bbox frame and keep polygons that contain a point on the LEFT of the line (OSM convention).
        lines = lines.to_crs(cfg.epsg)
        frame = box(*gpd.GeoSeries([box(w, s, e, n)], crs=4326).to_crs(cfg.epsg).total_bounds)
        merged = unary_union(list(lines.geometry) + [frame.boundary])
        polys = list(polygonize(merged))
        land_parts = []
        for pg in polys:
            probe = pg.representative_point()
            # land iff the nearest coastline segment has the probe on its left
            near = lines.geometry.distance(probe).idxmin()
            ln = lines.geometry.loc[near]
            d = ln.project(probe)
            a, b = ln.interpolate(max(d - 1, 0)), ln.interpolate(min(d + 1, ln.length))
            cross = (b.x - a.x) * (probe.y - a.y) - (b.y - a.y) * (probe.x - a.x)
            if cross > 0:
                land_parts.append(pg)
        land = unary_union(land_parts)
        coast = True
    water = gpd.read_parquet(cfg.paths.interim / "osm_water.parquet")
    if len(water):  # inland water (and bay polygons) are not land area
        land = land.difference(unary_union(water[~water.geometry.is_empty].geometry.to_crs(cfg.epsg).buffer(0)))
    cache.parent.mkdir(parents=True, exist_ok=True)
    gpd.GeoDataFrame({"coast": [coast]}, geometry=[land], crs=cfg.epsg).to_parquet(cache)
    return land


# ----------------------------------------------------------------------------------------- build the grids product
def _cover_percent(src_paths: list[Path], kind: str, cfg: CityConfig, dst: Path, res: float, bounds) -> None:
    """Warp the source file(s) into the city grid as uint8 percent cover (0..100), 255 = nodata (mosaic: first valid wins)."""
    import rasterio
    from rasterio.warp import Resampling, reproject
    thr = cfg.tuning.min_tree_height_m
    x0, y0, x1, y1 = bounds
    W, H = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
    tr = rasterio.transform.from_origin(x0, y1, res, res)
    out = np.full((H, W), 255, dtype="uint8")
    for src_path in src_paths:
        with rasterio.open(src_path) as ds:
            if kind == "worldcover":  # 0 = no data
                tmp = np.zeros((H, W), dtype="uint8")
                reproject(rasterio.band(ds, 1), tmp, dst_transform=tr, dst_crs=cfg.epsg, dst_nodata=0,
                          resampling=Resampling.nearest)
                ok = tmp != 0
                val = np.where(tmp == 10, 100, 0)
            else:
                tmp = np.full((H, W), 255, dtype="uint8")
                nd = ds.nodata if ds.nodata is not None else 255
                reproject(rasterio.band(ds, 1), tmp, dst_transform=tr, dst_crs=cfg.epsg, dst_nodata=255, src_nodata=nd,
                          resampling=Resampling.average if kind == "tcd" else Resampling.nearest)
                ok = tmp != 255
                if kind == "tcd":
                    ok &= tmp <= 100
                    val = tmp
                else:
                    val = np.where(tmp >= thr, 100, 0)
        take = ok & (out == 255)
        out[take] = val[take]
    with rasterio.open(dst, "w", driver="GTiff", height=H, width=W, count=1, dtype="uint8", crs=cfg.epsg, transform=tr,
                       nodata=255, compress="deflate", tiled=True, blockxsize=256, blockysize=256) as o:
        o.write(out, 1)


def native_res(kind: str) -> float:
    return {"meta1m": 1.0, "mdsnv": 2.5, "worldcover": 10.0, "tcd": 10.0}[kind]


def build(cfg: CityConfig, force: bool = False, log=print) -> dict:
    """fetch -> cover raster (city CRS) -> canopy/land grids. Receipted, so a rerun is a no-op."""
    import rasterio
    from rasterio.features import rasterize

    kind = cfg.canopy_source
    if kind == "chm":
        return {"source": kind, "note": "uses own LiDAR CHM; nothing to build"}
    gp = grids_path(cfg)
    led = Receipts(cfg.paths.interim / "canopy" / "receipts.jsonl")
    if led.done(f"grids_{kind}") and gp.exists() and not force:
        log(f"canopy[{kind}]: cached {gp}")
        return led.get(f"grids_{kind}")
    srcs = FETCHERS[kind](cfg)  # download cache is separate from --force (which only rebuilds the grids)
    log(f"canopy[{kind}]: {len(srcs)} source file(s) ready: {[p.name for p in srcs]}")
    cell = cfg.tuning.canopy_grid_m
    res = native_res(kind)
    x0, y0, x1, y1 = padded_bbox(cfg, cfg.epsg)
    x0, y0 = math.floor(x0 / cell) * cell, math.floor(y0 / cell) * cell
    x1, y1 = math.ceil(x1 / cell) * cell, math.ceil(y1 / cell) * cell
    cover = cfg.paths.interim / "canopy" / f"cover_{kind}.tif"
    cover.parent.mkdir(parents=True, exist_ok=True)
    _cover_percent(srcs, kind, cfg, cover, res, (x0, y0, x1, y1))
    land = land_polygons(cfg)
    H, W = int(round((y1 - y0) / cell)), int(round((x1 - x0) / cell))
    f = int(round(cell / res))
    canopy, landm = np.zeros((H, W), "float32"), np.zeros((H, W), "float32")
    strip = max(f, int(4000 / res) // f * f)  # rows of the cover raster per strip
    with rasterio.open(cover) as ds:
        for r0 in range(0, ds.height, strip):
            h = min(strip, ds.height - r0)
            h -= h % f
            if h <= 0:
                break
            win = rasterio.windows.Window(0, r0, ds.width - ds.width % f, h)
            a = ds.read(1, window=win)
            tr = ds.window_transform(win)
            lm = rasterize([(land, 1)], out_shape=a.shape, transform=tr, fill=0, dtype="uint8").astype(bool)
            valid = (a != 255) & lm
            pct = np.where(valid, a, 0).astype("float32") / 100.0
            c = pct.reshape(h // f, f, -1, f).sum(axis=(1, 3)) * res * res
            l_ = valid.reshape(h // f, f, -1, f).sum(axis=(1, 3)).astype("float32") * res * res
            rr = r0 // f
            canopy[rr:rr + c.shape[0], :c.shape[1]] = c
            landm[rr:rr + c.shape[0], :c.shape[1]] = l_
    np.savez_compressed(gp, canopy=canopy, land=landm, x0=x0, ytop=y1, cell=cell)
    info = {"source": kind, "files": [p.name for p in srcs], "native_res_m": res, "mask_only": kind == "worldcover",
            "canopy_km2": float(canopy.sum() / 1e6), "land_km2": float(landm.sum() / 1e6),
            "canopy_share_pct": float(100 * canopy.sum() / max(landm.sum(), 1)), "grid_shape": [H, W]}
    led.record(f"grids_{kind}", **info)
    log(f"canopy[{kind}]: {info['canopy_km2']:.1f} km2 canopy over {info['land_km2']:.1f} km2 land "
        f"({info['canopy_share_pct']:.1f} %)")
    return info
