"""Tiny synthetic city used to exercise the whole chain offline (and as the city-generality regression).

1x1 km at UTM 31N (E 500000-501000, N 4400000-4401000). Flat-ish ground (1 % slope), 6 buildings (9 m),
trees placed so that building 0 has a 4-tree cluster, building 1 is isolated, and a wall (building 3, 14 m) screens
a tree from building 2. OSM: a street grid, one 40x40 m park, two suburbs, a municipality boundary.
Written in the same formats the real adapters read (LAZ 1.4, Catastro GML, OSM PBF) so adapters are tested too.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import laspy
import numpy as np
import osmium
import yaml
from pyproj import Transformer
from shapely.geometry import box

X0, Y0, S = 500000.0, 4400000.0, 1000.0
BUILDINGS = [  # x, y (lower-left, relative to tile), w, h, height
    (100, 100, 20, 15, 9), (700, 700, 20, 15, 9), (400, 300, 20, 15, 9), (440, 330, 8, 30, 14),
    (200, 600, 20, 15, 9), (800, 150, 20, 15, 9)]
TREES = [  # x, y, height, radius
    (95, 125, 10, 3.5), (130, 130, 9, 3.5), (110, 85, 11, 3.5), (125, 95, 8, 3.2),   # cluster around b0
    (470, 345, 10, 3.5),                                                              # behind the wall of b2
    (600, 900, 9, 3.5), (250, 820, 9, 3.5)]
PARK = (300, 500, 40, 40)


def tuning(overrides: dict | None = None) -> dict:
    from tree_canopy.newcity import TUNING
    t = dict(TUNING)
    t.update(canopy_radius_m=150.0, min_disc_land_ratio=0.1, canopy_grid_m=5.0)
    t.update(overrides or {})
    return t


def _ground(x, y):
    return 10.0 + 0.01 * x


def make_laz(path: Path, seed: int = 1, density: float = 6.0) -> None:
    rng = np.random.default_rng(seed)
    n = int(S * S * density)
    x, y = rng.uniform(0, S, n), rng.uniform(0, S, n)
    z = _ground(x, y)
    cls = np.full(n, 2, dtype=np.uint8)
    for bx, by, w, h, hh in BUILDINGS:
        m = (x >= bx) & (x <= bx + w) & (y >= by) & (y <= by + h)
        z[m] += hh
        cls[m] = 6
    for tx, ty, th, r in TREES:
        d = np.hypot(x - tx, y - ty)
        m = (d <= r) & (cls == 2)
        prof = th * np.sqrt(np.clip(1 - (d[m] / r) ** 2, 0, 1)) * 0.5 + th * 0.5
        z[m] += prof
        cls[m] = 5
    hdr = laspy.LasHeader(point_format=6, version="1.4")
    hdr.scales, hdr.offsets = [0.01, 0.01, 0.01], [X0, Y0, 0]
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = x + X0, y + Y0, z
    las.classification = cls
    path.parent.mkdir(parents=True, exist_ok=True)
    las.write(str(path))


def make_catastro(d: Path, code: str = "99001") -> None:
    d.mkdir(parents=True, exist_ok=True)
    geoms = [box(X0 + bx, Y0 + by, X0 + bx + w, Y0 + by + h) for bx, by, w, h, _ in BUILDINGS]
    ids = [f"90000{i}AA0000A" for i in range(len(geoms))]
    blds = gpd.GeoDataFrame({"localId": ids, "currentUse": ["1_residential"] * len(geoms),
                             "numberOfDwellings": [4] * len(geoms)}, geometry=geoms, crs=25831)
    parts = gpd.GeoDataFrame({"localId": [f"{i}_part1" for i in ids], "numberOfFloorsAboveGround": [3] * len(ids)},
                             geometry=geoms, crs=25831)
    blds.to_file(d / f"A.ES.SDGC.BU.{code}.building.gml", driver="GML")
    parts.to_file(d / f"A.ES.SDGC.BU.{code}.buildingpart.gml", driver="GML")


def make_osm(path: Path) -> None:
    tr = Transformer.from_crs(25831, 4326, always_xy=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    w = osmium.SimpleWriter(str(path))
    nid = [0]

    def node(x, y):
        nid[0] += 1
        lon, lat = tr.transform(X0 + x, Y0 + y)
        w.add_node(osmium.osm.mutable.Node(id=nid[0], location=(lon, lat)))
        return nid[0]

    wid = [0]

    def way(pts, tags):
        ids = [node(*p) for p in pts]
        wid[0] += 1
        w.add_way(osmium.osm.mutable.Way(id=wid[0], nodes=ids, tags=tags))

    for v in range(0, 1001, 100):  # street grid on shared nodes
        pass
    grid = {}
    for i in range(11):
        for j in range(11):
            grid[(i, j)] = node(i * 100, j * 100)
    for i in range(11):
        for j in range(10):
            for a, b, name in ((grid[(i, j)], grid[(i, j + 1)], "v"), (grid[(j, i)], grid[(j + 1, i)], "h")):
                wid[0] += 1
                w.add_way(osmium.osm.mutable.Way(id=wid[0], nodes=[a, b], tags={"highway": "residential"}))

    def ring(x, y, ww, hh):
        return [(x, y), (x + ww, y), (x + ww, y + hh), (x, y + hh), (x, y)]
    ids = []
    pts = ring(*PARK)
    nn = [node(*p) for p in pts[:-1]]
    wid[0] += 1
    w.add_way(osmium.osm.mutable.Way(id=wid[0], nodes=nn + [nn[0]], tags={"leisure": "park", "name": "Parc"}))
    for name, rect, tags in (("Fixtown", (-10, -10, 1020, 1020), {"boundary": "administrative", "admin_level": "8"}),
                             ("Nord", (0, 500, 1000, 500), {"place": "suburb"}),
                             ("Sud", (0, 0, 1000, 500), {"place": "suburb"})):
        nn = [node(*p) for p in ring(*rect)[:-1]]
        wid[0] += 1
        w.add_way(osmium.osm.mutable.Way(id=wid[0], nodes=nn + [nn[0]], tags={**tags, "name": name}))
    w.close()


def make_config(root: Path, slug: str = "fixtown", tune: dict | None = None) -> Path:
    tr = Transformer.from_crs(25831, 4326, always_xy=True)
    w, s = tr.transform(X0 - 20, Y0 - 20)
    e, n = tr.transform(X0 + S + 20, Y0 + S + 20)
    cfg = {
        "slug": slug, "display_name": "Fixtown", "region": "Nowhere", "epsg": 25831,
        "bbox_wgs84": [round(w, 5), round(s, 5), round(e, 5), round(n, 5)],
        "catastro_municipality_codes": ["99001"],
        "admin_levels": {"municipality_osm_name": "Fixtown", "municipality_osm_level": 8, "district_osm_level": None,
                         "neighbourhood_osm_levels": [10], "neighbourhood_osm_places": ["suburb"],
                         "min_coverage": 0.95, "fallback_to_municipality": False, "neighbourhood_providers": [{"kind": "osm"}]},
        "canopy_source": "chm", "pnoa_coverage": "TEST", "pnoa_tile_size_m": 1000, "pnoa_est_tile_mb": 100, "pnoa_tile_keys": ["500-4400"],
        "pnoa_manifest_url": None, "osm_extract_url": "https://example.invalid/fixtown-latest.osm.pbf",
        "osm_clip_categories": ["green", "water", "paths"], "tuning": tuning(tune), "attribution": "synthetic",
    }
    p = root / "configs" / "cities"
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{slug}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return p / f"{slug}.yaml"


def build(root: Path, slug: str = "fixtown", with_laz: bool = True) -> str:
    make_config(root, slug)
    make_catastro(root / "data" / "raw" / "catastro" / slug)
    make_osm(root / "data" / "raw" / "osm" / "fixtown-latest.osm.pbf")
    if with_laz:
        make_laz(root / "data" / "raw" / "pnoa" / slug / "PNOA_TEST_500-4400_NPC03.laz")
    return slug
