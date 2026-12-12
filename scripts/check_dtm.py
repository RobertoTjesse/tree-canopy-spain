"""Sanity-check the DTM: elevations must be plausible for Palma (sea level ~0, hills up to ~500 m)."""
import numpy as np
import rasterio
from rasterio.windows import from_bounds

DTM = "data/interim/palma/dtm/dtm.vrt"
WINDOWS = {
    "city centre (471-472E, 4380-4381N)": (471000, 4380000, 472000, 4381000),
    "coast/port (465-466E, 4376-4377N)": (465000, 4376000, 466000, 4377000),
    "hills NW (468-469E, 4384-4385N)": (468000, 4384000, 469000, 4385000),
}

with rasterio.open(DTM) as d:
    for name, (x0, y0, x1, y1) in WINDOWS.items():
        a = d.read(1, window=from_bounds(x0, y0, x1, y1, d.transform),
                   boundless=True, fill_value=-9999)
        v = a[a > -9990]
        if v.size:
            print(f"{name:38s} n={v.size:8d} min={v.min():7.2f} med={np.median(v):7.2f} "
                  f"max={v.max():7.2f} cover={v.size / a.size * 100:5.1f}%")
        else:
            print(f"{name:38s} EMPTY")
