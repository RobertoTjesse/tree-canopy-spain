"""aggregate: per-dwelling → per-barri → per-district → city rollups, plus coverage.md."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from .config import CityConfig

INDS = {"3": ("has_3", "rule3_status"), "30": ("has_30", "rule30_status"), "300": ("has_300", "rule300_status")}


def _roll(df: pd.DataFrame, by: str) -> pd.DataFrame:
    rows = []
    for key, g in df.groupby(by, dropna=False):
        r = {by: key, "n_parts": len(g), "n_dwellings_declared": float(g["dwelling_weight"].sum())}
        w = g["dwelling_weight"].astype(float)
        for name, (col, _) in INDS.items():
            v = g[col].dropna()
            r[f"n_valued_{name}"] = len(v)
            r[f"share_has_{name}"] = float(v.astype(float).mean()) if len(v) else np.nan
            ww = w[v.index]
            r[f"share_has_{name}_weighted"] = float(np.average(v.astype(float), weights=ww)) if len(v) and ww.sum() > 0 else np.nan
        c = g["canopy_pct_500m"].dropna().astype(float)
        r["mean_canopy_pct_500m"] = float(c.mean()) if len(c) else np.nan
        d = g["dist_green_m"].dropna().astype(float)
        r["median_dist_green_m"] = float(d.median()) if len(d) else np.nan
        rows.append(r)
    return pd.DataFrame(rows)


def aggregate(cfg: CityConfig, g: gpd.GeoDataFrame, layers: dict, status: dict, out=None) -> dict:
    out = out or cfg.paths.outputs
    out.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(g.drop(columns="geometry"))
    rep = json.loads((cfg.paths.interim / "admin_coverage.json").read_text())
    barris = _roll(df, "barri_id").merge(layers["barri"], left_on="barri_id", right_on="unit_id", how="left")
    barris = gpd.GeoDataFrame(barris, geometry="geometry", crs=cfg.epsg)
    barris["tier"] = rep["tier"]
    barris.to_parquet(out / "barris.geoparquet")
    barris.drop(columns="geometry").to_csv(out / "barris.csv", index=False)
    if "district" in layers:
        d = _roll(df, "district_id").merge(layers["district"], left_on="district_id", right_on="unit_id", how="left")
        gpd.GeoDataFrame(d, geometry="geometry", crs=cfg.epsg).to_parquet(out / "districts.geoparquet")
        d.drop(columns="geometry").to_csv(out / "districts.csv", index=False)
    city = _roll(df.assign(city=cfg.slug), "city")
    city.to_csv(out / "city.csv", index=False)
    write_coverage(cfg, df, rep, status, out)
    return {"barris": len(barris), "city": city.iloc[0].to_dict()}


def write_coverage(cfg: CityConfig, df: pd.DataFrame, admin_rep: dict, status: dict, out=None) -> None:
    out = out or cfg.paths.outputs
    n = len(df)
    L = [f"# Coverage — {cfg.display_name} ({cfg.slug})", "",
         f"Rows (Catastro buildingparts): {n:,}. Catastro-declared dwellings in those buildings: "
         f"{df['dwelling_weight'].sum():,.0f}.", "",
         "## Indicators: valued vs excluded", "", "| indicator | valued | excluded | reasons |", "|---|---|---|---|"]
    for name, (col, st) in INDS.items():
        v = int(df[col].notna().sum())
        reasons = df.loc[df[col].isna(), st].value_counts().to_dict()
        L.append(f"| {name} | {v:,} | {n - v:,} | {reasons or '-'} |")
        if status.get(f"rule{name}", "").startswith("blocked"):
            L.append(f"|  |  |  | **{status[f'rule{name}']}** |")
    L += ["", "## Admin tier", "",
          f"- aggregation tier: **{admin_rep['tier']}** (coverage {admin_rep['tier_coverage']:.2%})",
          f"- best neighbourhood provider: {admin_rep.get('best_provider')} at {admin_rep.get('best_coverage', 0):.2%} "
          f"(gate {cfg.admin_levels.min_coverage:.0%})"]
    for p in admin_rep["providers"]:
        L.append(f"  - {p['kind']}: {p['status']} " + (f"coverage {p['coverage']:.2%}" if p["status"] == "ok" else p.get("error", "")[:160]))
    unassigned = int(df["barri_id"].isna().sum())
    L += ["", f"Dwellings outside any aggregation polygon: {unassigned:,}", ""]
    if out == cfg.paths.outputs:  # canopy-source sections (written by rule.py into canopy_<src>/comparison.md) survive reruns
        for frag in sorted(out.glob("canopy_*/comparison.md")) + sorted(out.glob("coverage_fragments/*.md")):
            L += ["", frag.read_text(encoding="utf-8")]  # written by scripts/diagnostics (urban/forest split, palm proxy)
    (out / "coverage.md").write_text("\n".join(L), encoding="utf-8")
