"""Urban vs woodland split of crowns and of rule 3: python scripts/diagnostics/urban_forest_split.py palma

Woodland = OSM natural=wood | landuse=forest (OSM scrub/heath/garden are NOT woodland). All crowns stay in rule 3 (owner
decision); this only makes visible how much of the result comes from woodland crowns. Dwelling dependence = rule 3 re-run
with the woodland crowns removed as observers (tiles in viewshed_nowood/, production untouched).
Writes data/outputs/<city>/coverage_fragments/urban_forest.md (appended to coverage.md by aggregate.write_coverage).
"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from tree_canopy.config import load_city_config
from tree_canopy.indicators.rule3 import rule3
from tree_canopy.itd import load_trees
from tree_canopy.sources.catastro import load_dwellings

if __name__ == "__main__":
    cfg = load_city_config(sys.argv[1])
    dw, bld = load_dwellings(cfg)
    trees = load_trees(cfg)
    for c in ("x", "y", "height_m"):
        trees[c] = pd.to_numeric(trees[c], errors="coerce")
    trees = trees[trees[["x", "y", "height_m"]].notna().all(axis=1)].reset_index(drop=True)
    pts = shapely.points(trees.x.to_numpy(), trees.y.to_numpy())

    wood = gpd.read_file(cfg.paths.raw_osm / "islas-baleares-latest.osm.pbf", layer="multipolygons", engine="pyogrio",
                         where="natural = 'wood' OR landuse = 'forest'", bbox=(2.4, 39.0, 3.1, 39.8)).to_crs(cfg.epsg)
    wood.to_parquet(cfg.paths.interim / "osm_wood.parquet")
    wtree = shapely.STRtree(wood.geometry.to_numpy())
    ci, _ = wtree.query(pts, predicate="within")
    in_wood = np.zeros(len(trees), bool)
    in_wood[ci] = True
    dtree = shapely.STRtree(dw.geometry.to_numpy())
    di, _ = dtree.query(pts, predicate="dwithin", distance=cfg.tuning.rule3_radius_m)
    contrib = np.zeros(len(trees), bool)
    contrib[di] = True
    n = len(trees)
    L = [f"## Urban vs woodland split (rule 3 uses ALL crowns, forest included)", "",
         f"Woodland = OSM `natural=wood` / `landuse=forest` ({len(wood):,} polygons, {wood.geometry.area.sum() / 1e6:.1f} km2 in the "
         f"Palma extent). OSM woodland is incomplete on Mallorca (scrub/garrigue and unmapped pine stands are not in it), so the "
         f"woodland shares below are a LOWER bound.", "",
         "| crowns | n | share |", "|---|---|---|",
         f"| all ITD crowns | {n:,} | 100 % |",
         f"| inside OSM woodland | {in_wood.sum():,} | {100 * in_wood.mean():.1f} % |",
         f"| within {cfg.tuning.rule3_radius_m:.0f} m of a dwelling polygon (can ever count for rule 3) | {contrib.sum():,} | {100 * contrib.mean():.1f} % |",
         f"| ... of those, inside OSM woodland | {(contrib & in_wood).sum():,} | {100 * (contrib & in_wood).sum() / contrib.sum():.2f} % of contributing |", ""]
    print("\n".join(L))
    d = pd.DataFrame(gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet"))[
        ["dwelling_id", "district_id", "dwelling_weight", "trees_visible", "has_3", "rule3_status"]]
    names = gpd.read_parquet(cfg.paths.outputs / "districts.geoparquet")[["district_id", "name"]]
    d = d.merge(names, on="district_id", how="left").fillna({"name": "(outside)"})
    out = rule3(cfg, dw, trees[~in_wood], str(cfg.paths.chm / "obs.vrt"), tag="nowood", force=True)
    d = d.merge(out[["dwelling_id", "trees_visible", "has_3"]].rename(columns={"trees_visible": "tv_nowood", "has_3": "has3_nowood"}),
                on="dwelling_id")
    ok = d[d.rule3_status == "ok"].copy()
    ok["w"] = ok.dwelling_weight.astype(float)
    rows = []
    for unit, g in [("CITY", ok)] + list(ok.groupby("name")):
        w = g.w
        a, b = g.has_3.astype(bool), g.has3_nowood.astype(bool)
        tv, tn = g.trees_visible.astype(float), g.tv_nowood.astype(float)
        rows.append({"unit": unit, "parts": len(g),
                     "dw>=3 % (all crowns)": 100 * np.average(a, weights=w) if w.sum() else np.nan,
                     "dw>=3 % (no woodland)": 100 * np.average(b, weights=w) if w.sum() else np.nan,
                     "dw that need woodland to reach 3 %": 100 * np.average(a & ~b, weights=w) if w.sum() else np.nan,
                     "visible trees from woodland %": 100 * (1 - tn.sum() / max(tv.sum(), 1))})
    t = pd.DataFrame(rows).round(2)
    L += ["Dwellings (dwelling-weighted; woodland crowns removed and rule 3 re-run):", "",
          "| unit | parts | dw>=3 % all crowns | dw>=3 % no woodland | dw that need woodland to reach 3 % | visible trees from woodland % |",
          "|---|---|---|---|---|---|"]
    for _, r in t.iterrows():
        L.append("| " + " | ".join(str(r[c]) for c in t.columns) + " |")
    p = cfg.paths.outputs / "coverage_fragments"
    p.mkdir(exist_ok=True)
    (p / "urban_forest.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(t.to_string(index=False))
