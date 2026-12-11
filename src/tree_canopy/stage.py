"""stage: fetch/clip every non-LiDAR input and resolve PNOA tiles for one city."""

from __future__ import annotations

import json

from .config import CityConfig
from .sources import admin, catastro, osm, pnoa


def stage(cfg: CityConfig, force: bool = False, log=print) -> dict:
    rep: dict = {"city": cfg.slug}
    rep["catastro"] = catastro.stage_catastro(cfg, force=force)
    dw, blds = catastro.load_dwellings(cfg, cache=not force)
    rep["dwellings_rows"] = int(len(dw))
    rep["buildings"] = int(len(blds))
    rep["dwellings_declared_by_catastro"] = int(blds.get("dwellings_in_building", 0).sum()) if "dwellings_in_building" in blds else None
    log(f"catastro: {rep['dwellings_rows']:,} buildingparts, {rep['buildings']:,} buildings")
    rep["osm"] = {k: str(v) for k, v in osm.clip_osm(cfg, force=force).items()}
    rep["admin"] = admin.resolve_admin(cfg, dw, force=force)
    a = rep["admin"]
    log(f"admin: tier={a['tier']} tier_coverage={a['tier_coverage']:.2%} best={a['best_provider']}@{a['best_coverage']:.2%}")
    layers = admin.load_layers(cfg)
    footprint = layers["municipality"].geometry.union_all() if "municipality" in layers else None
    res = pnoa.resolve(cfg, footprint)
    rep["pnoa"] = {k: v for k, v in res.items() if k != "entries"} | {"entries": len(res["entries"])}
    log(f"pnoa: need {len(res['needed'])} tiles (~{res['est_gb']} GB planning est.), "
        f"{len(res['entries'])} resolved, {len(res['missing'])} missing")
    if res["missing"]:
        rep["pnoa"]["manual_export"] = pnoa.manual_export_instructions(cfg, res["needed"])
        log("pnoa: MANUAL EXPORT REQUIRED — " + rep["pnoa"]["manual_export"])
    if res["entries"]:
        rep["pnoa"]["download"] = pnoa.download(cfg, res)
    (cfg.paths.results / "stage_report.json").write_text(json.dumps(rep, indent=2, default=str))
    return rep
