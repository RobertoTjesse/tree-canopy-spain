"""Aggregate the Palma 3-30-300 results onto OSM barris (neighbourhoods) for the web viewer.

The district tier was a fallback because the OSM admin_level=10 extraction found nothing; the
place=suburb|neighbourhood|quarter polygons in the Balearic extract do carry Palma's barris, so the
250 k part-level results are joined onto them here. Reports coverage before anything is published.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
OUT = Path.home() / "repos/palma-330300-viewer/data"
WGS = 4326


def main() -> None:
    muni = gpd.read_parquet(REPO / "data/interim/palma/admin_municipality.parquet").to_crs(25831)
    barris = gpd.read_file(REPO / "data/interim/palma/osm_barris/barris_osm.gpkg").to_crs(25831)
    barris = barris[barris.geometry.intersects(muni.union_all())].copy()
    barris["geometry"] = barris.geometry.intersection(muni.union_all())
    barris = barris[~barris.geometry.is_empty]
    barris["osm_barri"] = np.arange(len(barris))
    print(f"barris en Palma: {len(barris)}")

    dw = gpd.read_parquet(REPO / "data/outputs/palma/dwellings.geoparquet").to_crs(25831)
    dw["w"] = pd.to_numeric(dw["dwelling_weight"], errors="coerce").fillna(0.0)
    for c in ("has_3", "has_30", "has_300"):
        dw[c] = pd.to_numeric(dw[c], errors="coerce")
    dw["canopy"] = pd.to_numeric(dw["canopy_pct_500m"], errors="coerce")

    joined = gpd.sjoin(dw, barris[["osm_barri", "geometry"]], how="left", predicate="within")
    matched = joined["osm_barri"].notna().sum()
    print(f"viviendas/partes dentro de un barrio: {matched:,} de {len(dw):,} "
          f"({matched / len(dw) * 100:.1f} %)")
    print(f"viviendas declaradas cubiertas: {joined.loc[joined.osm_barri.notna(), 'w'].sum():,.0f} "
          f"de {dw['w'].sum():,.0f}")

    def rate(frame, col):
        v = frame[col]
        denom = v.notna().sum()
        if not denom:
            return np.nan
        return float((v == 1).sum() / denom)

    def wrate(frame, col):
        v = frame[col]
        w = frame.loc[v.notna(), "w"]
        tot = w.sum()
        return float((w * (v[v.notna()] == 1)).sum() / tot) if tot else np.nan

    rows = []
    for bid, g in joined[joined.osm_barri.notna()].groupby("osm_barri"):
        rows.append({
            "osm_barri": int(bid),
            "n_parts": int(len(g)),
            "n_dwellings": float(g["w"].sum()),
            "s3": rate(g, "has_3"), "s3w": wrate(g, "has_3"),
            "s30": rate(g, "has_30"), "s30w": wrate(g, "has_30"),
            "s300": rate(g, "has_300"), "s300w": wrate(g, "has_300"),
            "canopy": float(g["canopy"].mean()),
        })
    agg = pd.DataFrame(rows)

    out = barris.merge(agg, on="osm_barri", how="left")
    out["name"] = out["name"].fillna("(sense nom)")
    out = out.to_crs(WGS)
    out["geometry"] = out.geometry.simplify(0.00003)

    payload = json.loads(out[["osm_barri", "name", "place", "n_parts", "n_dwellings",
                              "s3", "s3w", "s30", "s30w", "s300", "s300w", "canopy",
                              "geometry"]].to_json())
    (OUT / "barris.json").write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    print(f"escrito {OUT / 'barris.json'} ({len(payload['features'])} barrios, "
          f"{(OUT / 'barris.json').stat().st_size / 1e3:.0f} KB)")

    top = out.sort_values("n_dwellings", ascending=False).head(8)
    print("\nbarrios con más viviendas:")
    for r in top.itertuples():
        print(f"  {r.name[:28]:30s} {r.n_dwellings:7.0f} viv  3: {r.s3w*100:5.1f}%  "
              f"30: {r.s30w*100:4.1f}%  300: {r.s300w*100:5.1f}%")


if __name__ == "__main__":
    main()
