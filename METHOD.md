# METHOD — choices and the direction they push the numbers

Format: choice → why → effect on indicator values.

## Architecture
- One municipality per run; all paths namespaced by slug (`data/{raw,interim,outputs}/<slug>`, `results/<slug>`).
  OSM regional extracts are shared read-only in `data/raw/osm/`. Config model forbids unknown keys and has no
  defaults for city-varying fields.

## Data
- **Dwelling unit.** Spec says one row per Catastro buildingpart (250,852 for Palma). Catastro declares only
  179,548 dwellings (`numberOfDwellings`); parts are sub-volumes (median ~17 m²). Rows stay per-part (spec), each carries
  `dwellings_in_building`, `is_residential`; rollups report both unweighted (per part) and dwelling-weighted shares.
  Effect: per-part shares over-weight buildings with many parts; the weighted version is the better population proxy.
- **Admin units.** OSM first (measured). Palma: barri-level OSM coverage 17.57 % < 95 % → neighbourhood tier falls back to OSM
  districts (99.98 %). Effect: results are coarser than barris (5 units, not ~89); not comparable to Zuid-Holland buurt level
  until a barri layer is supplied. Never silently mixes sources.
- **Catastro TLS.** `verify=False` for www.catastro.hacienda.gob.es only (server sends an incomplete chain). Data is public;
  SHA-256 recorded in the ledger. No effect on numbers.
- **PNOA access.** No bot-guard bypass. Manual manifest export, once per municipality, cached.

## Green space & rule 300 (OSM only — computed for real on Palma)
- **Public green** = OSM `leisure` park | playground | recreation_ground | common | dog_park | nature_reserve, or
  `landuse` recreation_ground | village_green; ≥ 300 m²; `access=private|no` excluded. Forest/wood/scrub/heath/grass/garden are NOT
  parks (a first run that included them gave 72.9 % weighted for Palma; the stricter definition gives 60.2 %).
  Effect: stricter → lower rule-300 share. `nature_reserve` can include peri-urban land; only counts if reachable ≤ 300 m.
- **Entrance proxy**: any foot-network node within 5 m of the park polygon is an entrance (cost = its offset). Effect: slightly
  *optimistic* distance for parks fenced along a street (no true entrance test).
- **Network**: OSM highways except motorway/trunk/proposed/construction; `foot=no`, `access=private|no` removed; topology = shared
  vertices (1 cm merge), so unmarked crossings/bridges don't connect. Effect: can lengthen paths (pessimistic) where OSM misses nodes.
- **Snapping**: dwelling → nearest network node, ≤ 75 m else excluded `no_network` (Palma: 11,466 of 250,852). Distance = snap offset
  + network distance (node-to-node, not edge-projected) → slightly pessimistic. Dwelling inside a park = 0 m.
- Threshold 300 m is the rule itself (hard-coded in rule300.py); search cap `green_walk_max_m` = 1500 m.

## Rule 3 — viewshed FROM EACH TREE (computed for real on Palma; `indicators/rule3.py`)
Replaces the earlier dwelling-to-tree ray (it started inside the dwelling's own roof and counted 0.45 trees on average). Same method as
the Zuid-Holland pipeline: for every tree, a viewshed; a pixel's value = number of trees that can see it; dwellings sample that raster.
- **Observer** = the tree's canopy top: ITD `height_m` (HAG, 0.5 m CHM) at the tree pixel of the 1 m obstruction raster (additive on the
  pixel surface, not a constant). Plausibility fallback: canopy top ≤ 0 or > 35 m (local ground = 0 in a HAG frame) → observer 1.7 m above
  the pixel's surface; count reported in the run log (Palma: 161 of the 255,286 contributing trees).
- **Target** = every pixel within **30 m (2D)** at obstruction surface **+ 1.8 m** (eye/window height at the RECEIVING pixel). Visible if no
  obstruction pixel (buildings + all vegetation, 1 m max-HAG raster) on the line, sampled ≤ 1 px apart, rises above the sight line.
  Targets without LiDAR are never counted. Own-crown guard: samples < 1.5 px from the observer are ignored (neighbouring cells of the same
  crown sit beside the eye, and on a 1 m max-grid can equal the apex height).
- **Accumulator** 500 m tiles on the 1 m grid, **35 m halo** on every side (≥ 30 m); trees and obstructions in the halo are used; the array
  is cropped to the inner tile before writing (uint16, per-tile GeoTIFF in `data/interim/<city>/viewshed/`, mosaic = COG
  `data/outputs/<city>/tree_visibility.tif`). **No NoData value: 0 = no tree sees this pixel.** Area outside processed tiles (tiles without
  any dwelling) is also 0.
- **Prefilter**: only trees within 30 m of any dwelling polygon contribute (Palma: 1,337,909 → 292,765; it was 255,286 within 30 m of a centroid, which would drop trees that see the far side of a large part). Vectorised in numpy
  (`visible_from_trees`: trees × 2,821 disc pixels × ≤ 29 samples), tiles in 6 spawned worker processes: whole city in ~2 min.
- **Dwelling value** = **MAX of the accumulator over the Catastro buildingpart polygon** (owner decision: a home sees the trees if any
  part of it does). Pixels whose centre is inside the polygon, plus the representative-point pixel (so max >= the old centroid value);
  parts with no pixel centre inside fall back to every pixel they touch. Vectorised: one label raster per 500 m tile (`rasterio.features.rasterize`),
  one `np.maximum.at`; parts spanning a tile edge are handled in each tile and max-merged; the ~58 overlapping part pairs go to a second
  label layer. `has_3` = value >= 3; no LiDAR under any pixel of the part => `no_lidar_coverage`. Palma, dwelling-weighted >= 3: 45.9 % (centroid) -> 71.0 % (polygon max).
  Caution: max is an extreme-value statistic, so it rises with part size; compare cities only with the same sampling rule.
- **Ordering / SIGBUS**: `rule.py` runs the raster work (rule 30, rule 3) BEFORE rule 300; rule 300's OSM routing leaves GDAL state that
  makes `obs.vrt` reads die with SIGBUS (exit 138). Rule-3 workers are `spawn`ed (fresh GDAL) and VRT windows are read without
  `boundless=True` (`chm.read_clipped`).
- **Direction of each choice**: flat ground (HAG, no DTM) ± either way on slopes; observer at the canopy top and 30 m 2D range → more
  permissive than a person's eye line; target at roof + 1.8 m → dwellings sampled at a footprint centroid are "seen" from roof level, so
  tall buildings are generously served (parts-weighted share ≥ 3 is 57.6 % but dwelling-weighted 45.9 %); own-crown guard +
  1 px-spaced samples + nearest-pixel sampling → slightly permissive; max-HAG obstruction includes crowns, so trees screen each other
  (restrictive, realistic in summer foliage); ITD over-segmentation inflates counts, under-segmentation deflates them; the halo
  removes a seam undercount (10–12 % of area in the Dutch project); the prefilter changes nothing (a tree > 30 m from every dwelling
  cannot see a dwelling pixel within 30 m). Pixel distances are measured between pixel centres, so a tree 30.2 m (point) from a dwelling
  can still be counted.
- Dwellings with no LiDAR at their own pixel ⇒ excluded `no_lidar_coverage`. Validation: `scripts/validate_rule3.py` (distribution per
  district, ten dwellings recomputed tree-by-tree against the raster, one tree's viewshed).

## Audits (Palma, `scripts/diagnostics/`, logs in `logs/`)
- **Rule 30 = 0.0 % in Centre / Llevant is real, not a bug** (`audit_rule30.py`): canopy_pct_500m max is 18.3 % (Centre) and 20.2 % (Llevant),
  p99 18.1 / 18.5 %; threshold is on the same 0-100 scale; a direct disc recomputation from veg.vrt/obs.vrt matches the pipeline to 0.1 pt; denominator
  is land (LiDAR-covered) area, discs with < 50 % land are excluded (`truncated_disc`: 4,922 in Centre, 1,759 in Llevant - the seafront), not extrapolated.
  CHM canopy (>= 2 m, buildings masked) is ~3x the Meta 1 m canopy for the same dwellings (Centre 13.5 vs 4.4 %), r = 0.95.
- **Tall crowns** (`audit_tall_crowns.py`, `audit_tall_context.py`, `rule3_tall_filters.py`): 43,971 crowns (3.29 %) > 20 m, 244 > 35 m. Of the 244: 108 lie <= 2 m from a Catastro
  footprint (just outside the 0.75 m mask buffer; median crown 2.9 m2 - rooftop/parapet/facade returns), 64 are 2-25 m away, 72 are > 25 m away (25 on Cabrera, 38-44 m: implausible
  for the vegetation there). Not filtered in production. Rule 3 dwelling-weighted >= 3: all crowns 71.00 %, drop 108 rooftop-signature crowns 70.66 %, drop all 244 (> 35 m) 70.58 %.
- Urban/woodland split and palm proxy: `coverage.md` (fragments from `urban_forest_split.py`, `palm_proxy.py`).

## Rule 30 (fixture only; Palma BLOCKED)
- Pixel-based: canopy = veg-CHM pixels ≥ min height (2 m) outside buildings buffered 0.75 m; land = LiDAR-covered area (any non-excluded
  return, buildings included). Sea/voids have no returns → not land. Disc radius 500 m via FFT convolution on a 5 m grid; the disc is
  centred on the dwelling's 5 m cell (≤ 3.5 m position error). Discs with < 50 % of the full disc as land are excluded as
  `truncated_disc` (never extrapolated). Effect: masking buildings with a buffer removes some overhanging crown → slightly lower canopy.

## Rule 30 without LiDAR — canopy sources (`canopy_source`, `tree-canopy canopy`)
Palma rule 30 is currently computed from **`meta1m`**: Meta/WRI Global Canopy Height (v6 float, 1.19 m Web-Mercator pixels, AWS Open
Data bucket `dataforgood-fb-data`, anonymous HTTPS; Palma = quadkey tiles 122000031 + 122000120, 216 MB each, SHA-256 in
`data/raw/canopy/palma/receipts.jsonl`). A staged LiDAR CHM always wins over `canopy_source`; `rule3` never uses these sources.
- Canopy = height ≥ `min_tree_height_m` (2 m), nearest-neighbour warped to a 1 m EPSG:25831 grid (binary; no sub-pixel fraction).
  Buildings are NOT masked (the LiDAR path masks them with a 0.75 m buffer), so overhanging crowns count. Effect: slightly higher than the CHM path.
- Land = pixels inside an OSM-coastline land polygon minus OSM inland water (the model has no no-data over the sea). Same
  `canopy_radius_m` / `min_disc_land_ratio` (0.5 → `truncated_disc`) / 5 m FFT disc logic as the CHM path (`rule30_from_grids`).
- Extent = config bbox ∪ staged dwellings within 6 km of it, +700 m. Cabrera (49 parts) is outside → `no_lidar_coverage`, reported.
- Model caveats (direction): a canopy-height *model* trained on ALS/GEDI/satellite imagery, not a measurement. Small or young street trees and
  trees under 2 m are likely under-detected (pushes cover DOWN, so `has_30` too); tall-tree height is known to be underestimated; the
  v6 product is a 2018–2020 composite so recent planting/loss is missing. Treat as ±several percentage points, not as parity with the Dutch BKB.
- Not interchangeable for rule 3: 10 m (`tcd`, `worldcover`) and 2.5 m (`mdsnv`) canopy keeps the **aggregate cover** (rule 30 survives
  aggregation to a 500 m disc) but loses **individual crowns** and the height/obstruction surface that rule 3 (≥ 3 trees *visible* within
  30 m) needs. Even the 1 m model is smoothed and not an ITD input. So with a LiDAR-free source rule 3 stays `blocked_no_lidar`.
- `tcd` (Copernicus HRL TCD 10 m, same definition as BKB; two tiles E36N18 + E37N18 for Palma) is implemented but unfetched: STAC works
  anonymously, the asset needs CDSE S3 keys. `mdsnv` needs a manual file drop. `worldcover` is a tree/not-tree mask (binary cover per 10 m pixel).
- **Which source made which number:** rule 30 in `data/outputs/palma/canopy_meta1m/` = Meta 1 m. Rule 300 everywhere = OSM. Rule 3 = none.
  Main `data/outputs/palma/{dwellings,barris,…}` are the earlier OSM-only outputs (rule 30 NA); only `coverage.md` gained the comparison section.
- The side-by-side "OSM" column is a **new proxy** (share of land within 500 m that is OSM park ≥ 300 m²), because no OSM-derived canopy
  figure existed. It is a floor (no street trees, gardens, woodland), so it must not be read as a competing estimate of canopy.

## CHM / ITD
- PDAL `filters.hag_nn` on class 2 ground (PNOA-classified), 30 m halo from neighbouring tiles; veg = classes 3,4,5 max HAG at 0.5 m;
  obstruction = all non-excluded returns max HAG at 1 m. Two PDAL invocations per tile (PDAL runs one leaf per pipeline).
- ITD: gaussian σ 0.75 m → local maxima (min distance 2 m, ≥ 2 m) → watershed; tree belongs to the tile holding its treetop.
  **Not calibrated**: the spec requires calibration against real crown-area distributions; blocked until real PNOA exists. On the
  synthetic fixture it recovers 7/7 planted trees, which says nothing about real canopies. Effect of mis-tuning: over-segmentation
  inflates trees_visible (rule 3 too generous); under-segmentation deflates it.
- Tuning keys live in the city config (required, no defaults).

## Aggregation
- Rollups report unweighted (per part) and dwelling-weighted shares. `dwelling_weight` = Catastro `numberOfDwellings` ÷ parts in the
  building, so Palma sums to Catastro's 179,548 declared dwellings.
- Admin tier is chosen per city by measured coverage: neighbourhood (≥ 95 %) → district → whole municipality (only if
  `fallback_to_municipality: true`) → loud failure. The chosen tier is stamped in `barris.*`, `coverage.md`, and the map.
