"""Time rule 3 on the N busiest 500 m tiles of a city: python scripts/rule3_probe.py palma [N] [workers]."""
import sys, time
import numpy as np
from tree_canopy.config import load_city_config
from tree_canopy.sources import catastro
from tree_canopy.itd import load_trees
from tree_canopy.indicators.rule3 import rule3

if __name__ == "__main__":
    cfg = load_city_config(sys.argv[1]); N = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    dw, _ = catastro.load_dwellings(cfg)
    k = (np.floor(dw.x / 500).astype(int).astype(str) + "_" + np.floor(dw.y / 500).astype(int).astype(str))
    top = k.value_counts().index[:N]
    sub = dw[k.isin(top)].reset_index(drop=True)
    print(len(dw), "dwellings;", len(sub), "in", N, "tiles", flush=True)
    t0 = time.time(); trees = load_trees(cfg); print("trees", len(trees), round(time.time() - t0, 1), "s", flush=True)
    t0 = time.time()
    out, st = rule3(cfg, sub, trees, str(cfg.paths.chm / "obs.vrt"), workers=w, force=True, return_stats=True)
    print(st, round(time.time() - t0, 1), "s")
    print(out.trees_visible.describe(), (out.has_3.astype(float)).mean())
