"""Check the absolute DSM: ground level plus roof relief must show up as a plausible surface."""
import subprocess

import numpy as np
import rasterio
from rasterio.windows import from_bounds

SRC = "data/interim/palma/dsm_abs.tif"
WINDOWS = {
    "city centre": (471000, 4380000, 472000, 4381000),
    "hills NW": (468000, 4384000, 469000, 4385000),
    "port/sea edge": (466500, 4378500, 467500, 4379500),
}

with rasterio.open(SRC) as d:
    for name, bounds in WINDOWS.items():
        a = d.read(1, window=from_bounds(*bounds, d.transform), boundless=True, fill_value=-9999)
        v = a[a > -9990]
        if v.size:
            print(f"{name:14s} n={v.size:8d} min={v.min():7.2f} med={np.median(v):7.2f} "
                  f"p99={np.percentile(v, 99):7.2f} max={v.max():7.2f} cover={v.size / a.size * 100:5.1f}%")

# hillshade of the centre: flat ground renders as flat grey, roofs render with edges and slopes
subprocess.run(
    ["gdaldem", "hillshade", "-q", "-az", "315", "-alt", "45",
     "-compute_edges", SRC, "/tmp/dsm_hillshade.tif"],
    check=False,
)
subprocess.run(
    ["gdal_translate", "-q", "-of", "PNG", "-projwin", "471200", "4380600", "472200", "4379900",
     "-tr", "2", "2", "/tmp/dsm_hillshade.tif", "data/qgis/palma/preview_dsm_roofs.png"],
    check=False,
)
print("preview: data/qgis/palma/preview_dsm_roofs.png")
