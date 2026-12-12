# QGIS package for a city

Produces `data/qgis/<city>/palma_330300.qgz` plus a `vector/`+`raster/` folder. All datasources are
written **relative**, so the folder can be zipped and moved (Mac → Windows) and still opens.

## Build order

```bash
# 1. heights for 3D (roof height per building, from the PNOA obs surface)
.venv/bin/python scripts/building_heights.py          # -> data/interim/<city>/buildings_3d.parquet

# 2. ground DTM (only needed for 3D terrain). 271 tiles, ~25 min at 3 workers
.venv/bin/python scripts/build_dtm.py --workers 3     # -> data/interim/<city>/dtm/dtm.vrt

# 3. absolute DSM = DTM + obs (real roof shapes), then the clipped 2 m terrain COG
.venv/bin/python scripts/build_dsm.py                 # -> data/interim/<city>/dsm_abs.tif
gdal_translate -of COG -projwin <xmin> <ymax> <xmax> <ymin> -tr 2 2 \
    data/interim/<city>/dsm_abs.tif data/qgis/<city>/raster/terrain_dsm.tif

# 4. export, style, verify
.venv/bin/python scripts/export_qgis.py               # GeoPackages + focus_bbox.json
QGIS_PY scripts/build_qgis_project.py                 # the .qgz
QGIS_PY scripts/verify_qgis_project.py                # reopens it, renders preview_rule3.png
```

`QGIS_PY` on macOS is the bundled interpreter with its build-time prefix repaired:

```bash
export QGIS_PREFIX_PATH=/Applications/QGIS.app/Contents/MacOS
export PYTHONHOME=/Applications/QGIS.app/Contents/Frameworks
export PYTHONPATH=/Applications/QGIS.app/Contents/Frameworks/lib/python3.12/site-packages
export PROJ_DATA=/Applications/QGIS.app/Contents/Resources/qgis/proj
export GDAL_DATA=/Applications/QGIS.app/Contents/Resources/qgis/gdal
export QT_QPA_PLATFORM=offscreen            # for headless builds
/Applications/QGIS.app/Contents/MacOS/python3.12 script.py
```

**Never export these into a shell you then use for `.venv/bin/python`** — PYTHONHOME pointing at
QGIS makes the project venv die with `ModuleNotFoundError: No module named 'encodings'`.

## Traps found the hard way

| Symptom | Cause |
|---|---|
| Layer draws nothing | dwellings are **points**; a `QgsFillSymbol` on points paints nothing. Join rule values onto the buildingpart footprints instead. |
| Everything renders in a default purple | `QgsCategorizedSymbolRenderer` category values are type-strict under Qt6 (`QVariant(2) != QVariant(2LL)`). Use `QgsRuleBasedRenderer` with `"field" = 2` expressions. |
| Map appears empty after saving | `QgsProject.write()` stores **absolute** datasources whatever `Paths/Absolute` says. Post-process the `.qgz` and replace the base path with `./`. |
| Preview shows the basemap over the result | `QgsMapSettings.setLayers()` takes **top-to-bottom** order (first = topmost). Reversing it paints the base first. |
| 3D terrain flat | `obs`/`veg` are height **above ground**; you need DTM+obs for an absolute surface. `QgsDemTerrainSettings().setLayer(raster)` then `setTerrainSettings()`. |
| all 271 DTM tiles wrote one file | tile key index: `PNOA_2024_BAL_462-4382_H31_NPC03` → `split("_")[3]`, and a skip-if-exists guard turns that bug into 271 false successes. |

## Google Photorealistic 3D Tiles (optional, licence-bound)

QGIS 3.44 reads them as a tiled scene: Data Source Manager → Scene → New Cesium 3D Tiles Connection,
URL `https://tile.googleapis.com/v1/3dtiles/root.json?key=...`, or `scripts/add_google_3d.py`.
They carry their own terrain (set project terrain to Flat) and their terms forbid caching or
redistribution — fine to look at, not to ship in a delivered package. The LiDAR DSM above is the
licence-clean equivalent.
