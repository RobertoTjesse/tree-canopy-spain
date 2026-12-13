"""Aggregate the Palma 3-30-300 results onto the DIGITIZED official barris.

Barri polygons come from /tmp/palma_barris_digitized.geojson (digitized from the
IMI Palma 'Districtes i zones estadístiques' map, georeferenced to UTM31N/WGS84).
Same aggregation as barris_palma.py: join the 250k part-level results and compute
the dwelling-weighted shares per barri, then write the web viewer's barris.json.
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

REPO = Path(__file__).resolve().parents[1]
OUT = Path.home() / "repos/palma-330300-viewer/data"
SRC = REPO / "data/interim/palma/barris_digitized.geojson"
WGS = 4326


def main() -> None:
    barris = gpd.read_file(SRC).to_crs(25831)
    barris["geometry"] = barris.geometry.apply(lambda g: shapely.make_valid(g) if g else g)
    barris = barris[~barris.geometry.is_empty].copy()
    barris = barris.reset_index(drop=True)
    barris["osm_barri"] = np.arange(len(barris))
    barris["area_km2"] = barris.geometry.area / 1e6
    print(f"digitized barris: {len(barris)}  area sum {barris.area_km2.sum():.1f} km²")

    dw = gpd.read_parquet(REPO / "data/outputs/palma/dwellings.geoparquet").to_crs(25831)
    dw["w"] = pd.to_numeric(dw["dwelling_weight"], errors="coerce").fillna(0.0)
    for c in ("has_3", "has_30", "has_300"):
        dw[c] = pd.to_numeric(dw[c], errors="coerce")
    dw["canopy"] = pd.to_numeric(dw["canopy_pct_500m"], errors="coerce")

    joined = gpd.sjoin(dw, barris[["osm_barri", "geometry"]], how="left", predicate="within")
    matched = joined["osm_barri"].notna().sum()
    print(f"viviendas dentro de un barrio: {matched:,} de {len(dw):,} ({matched/len(dw)*100:.1f} %)")

    def rate(frame, col):
        v = frame[col]; d = v.notna().sum()
        return float((v == 1).sum() / d) if d else np.nan

    def wrate(frame, col):
        v = frame[col]; w = frame.loc[v.notna(), "w"]; t = w.sum()
        return float((w * (v[v.notna()] == 1)).sum() / t) if t else np.nan

    rows = []
    for bid, g in joined[joined.osm_barri.notna()].groupby("osm_barri"):
        rows.append({"osm_barri": int(bid), "n_parts": int(len(g)), "n_dwellings": float(g["w"].sum()),
                     "s3": rate(g, "has_3"), "s3w": wrate(g, "has_3"),
                     "s30": rate(g, "has_30"), "s30w": wrate(g, "has_30"),
                     "s300": rate(g, "has_300"), "s300w": wrate(g, "has_300"),
                     "canopy": float(g["canopy"].mean())})
    agg = pd.DataFrame(rows)

    out = barris.merge(agg, on="osm_barri", how="left")
    out["name"] = out["name"].fillna("(sense nom)")
    out["official_name"] = out["name"]
    out["barri_code"] = out["code"]
    out["place"] = "barri"
    out = out.to_crs(WGS)
    out["geometry"] = out.geometry.simplify(0.00002)

    cols = ["osm_barri", "name", "official_name", "barri_code", "district", "place",
            "n_parts", "n_dwellings", "s3", "s3w", "s30", "s30w", "s300", "s300w", "canopy",
            "area_km2", "geometry"]
    payload = json.loads(out[cols].to_json())
    (OUT / "barris.json").write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    print(f"escrito {OUT/'barris.json'} — {len(payload['features'])} barris, "
          f"{(OUT/'barris.json').stat().st_size/1e3:.0f} KB")

    top = out.sort_values("n_dwellings", ascending=False).head(10)
    print("\nbarris amb més viviendes:")
    for r in top.itertuples():
        print(f"  {r.name[:30]:32s} {r.n_dwellings:7.0f} viv  3:{r.s3w*100:5.1f}%  "
              f"30:{r.s30w*100:4.1f}%  300:{r.s300w*100:5.1f}%  ({r.area_km2:.1f} km²)")


if __name__ == "__main__":
    main()
