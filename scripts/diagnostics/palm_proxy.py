"""Palm undercount proxy in 3 neighbourhoods: python scripts/diagnostics/palm_proxy.py palma

No official barri layer is available (STATUS.md), so the 31 OSM place=suburb|neighbourhood polygons stand in. Picks, by rule:
dense centre = nearest to the Plaça Major (>= 1000 parts); leafy = highest mean canopy_pct_500m (>= 300 parts);
peripheral = farthest from the Plaça Major (>= 300 parts).
Palm-like crown = height 8-18 m AND crown_area / height^2 <= RATIO (loose 0.25, strict 0.15). Reference from the 68 OSM-tagged
palms (species:es=Palmera, ...) that have an ITD crown within 3 m: median area/h2 0.22, median height 10.7 m.
Writes data/outputs/<city>/coverage_fragments/palms.md.
"""
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

from tree_canopy.config import load_city_config

LOOSE, STRICT = 0.25, 0.15
if __name__ == "__main__":
    cfg = load_city_config(sys.argv[1])
    nb = gpd.read_parquet(cfg.paths.interim / "admin_partial_neighbourhood.parquet")
    dw = gpd.read_parquet(cfg.paths.outputs / "dwellings.geoparquet")
    tr = pd.read_parquet(cfg.paths.outputs / "trees.geoparquet", columns=["x", "y", "height_m", "crown_area_m2"])
    for c in tr:
        tr[c] = pd.to_numeric(tr[c], errors="coerce")
    tr = tr.dropna().reset_index(drop=True)
    pts = shapely.points(tr.x.to_numpy(), tr.y.to_numpy())
    st = shapely.STRtree(pts)
    cx, cy = Transformer.from_crs(4326, cfg.epsg, always_xy=True).transform(2.6502, 39.5696)  # Plaça Major
    rows = []
    for _, r in nb.iterrows():
        inside = dw.geometry.within(r.geometry)
        rows.append({"name": r["name"], "geom": r.geometry, "km2": r.geometry.area / 1e6, "parts": int(inside.sum()),
                     "canopy500": dw.loc[inside, "canopy_pct_500m"].mean(),
                     "dist_centre_km": np.hypot(r.geometry.centroid.x - cx, r.geometry.centroid.y - cy) / 1e3})
    c = pd.DataFrame(rows)
    c["parts_per_km2"] = c.parts / c.km2
    pick = {"dense centre": c[c.parts >= 1000].sort_values("dist_centre_km").iloc[0],
            "leafy": c[c.parts >= 300].sort_values("canopy500").iloc[-1],
            "peripheral": c[c.parts >= 300].sort_values("dist_centre_km").iloc[-1]}

    # reference: OSM-tagged palms vs ITD crowns
    pal = gpd.read_file(cfg.paths.raw_osm / "islas-baleares-latest.osm.pbf", layer="points", engine="pyogrio",
                        where="other_tags LIKE '%\"natural\"=>\"tree\"%'", bbox=tuple(cfg.bbox_wgs84)).to_crs(cfg.epsg)
    is_palm = pal.other_tags.fillna("").str.contains("palm|Phoenix|Washingtonia|Chamaerops|Arecaceae|Livistona|Trachycarpus|Palmera", case=False)
    ref = {}
    for nm, g in (("OSM palms", pal[is_palm]), ("other OSM trees", pal[~is_palm])):
        (i, j), d = st.query_nearest(g.geometry.values, max_distance=3, return_distance=True, all_matches=False)
        t = tr.iloc[j]
        ratio = t.crown_area_m2 / t.height_m ** 2
        ref[nm] = (len(g), len(j), t.height_m.median(), ratio.median(), ((t.height_m.between(8, 18)) & (ratio <= LOOSE)).mean())

    L = ["## Palm undercount proxy (3 neighbourhoods)", "",
         "The ITD finds crowns from a 0.75 m-smoothed CHM maximum; a palm is a thin crown on a bare stem, so palms are expected to be "
         "under-segmented and, at 5 pts/m2, partly missed. Accepted and documented (owner decision). There is no palm inventory here, so "
         "the size of the miss is bounded, not measured.", "",
         f"Palm-like crown = height 8-18 m and crown_area/height^2 <= {LOOSE} (loose) or <= {STRICT} (strict). It also matches narrow "
         "evergreens (cypress, columnar pine), so it is an UPPER bound on palms among detected crowns.", "",
         "Reference, OSM-tagged trees with an ITD crown within 3 m:", "",
         "| set | OSM points | with crown <=3 m | median height m | median area/h2 | share palm-like (loose) |", "|---|---|---|---|---|---|"]
    for k, (n, m, h, rr, sh) in ref.items():
        L.append(f"| {k} | {n} | {m} ({100 * m / n:.0f} %) | {h:.1f} | {rr:.2f} | {100 * sh:.0f} % |")
    L += ["", "Neighbourhoods (OSM place polygons, NOT the official barris):", "",
          "| role | name | km2 | dwelling parts | canopy 500 m % | crowns | crowns/ha | palm-like loose | /ha | share of crowns | palm-like strict | /ha |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for role, r in pick.items():
        ti = st.query(r.geom, predicate="contains")
        t = tr.iloc[ti]
        ratio = t.crown_area_m2 / t.height_m ** 2
        band = t.height_m.between(8, 18)
        lo, stt = int((band & (ratio <= LOOSE)).sum()), int((band & (ratio <= STRICT)).sum())
        ha = r.km2 * 100
        L.append(f"| {role} | {r['name']} | {r.km2:.2f} | {r.parts:,} | {r.canopy500:.1f} | {len(t):,} | {len(t) / ha:.1f} | {lo:,} | "
                 f"{lo / ha:.1f} | {100 * lo / max(len(t), 1):.1f} % | {stt:,} | {stt / ha:.1f} |")
    L += ["", "Reading: the OSM palms that ARE detected are matched at the same rate as other OSM trees, so there is no evidence of a "
          "palm-specific detection deficit in this sample; the matching rate (~40 %) mostly reflects OSM position error. "
          "The undercount is therefore not identifiable from this data; the palm-like counts above are the stock whose "
          "height/crown geometry is distinct and should be checked against the Ajuntament's tree inventory before any claim is made.", ""]
    p = cfg.paths.outputs / "coverage_fragments"
    p.mkdir(exist_ok=True)
    (p / "palms.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
