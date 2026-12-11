# STATUS — 330300 Spain v2 (reusable per-city pipeline; Palma = instance #1)

Branch `feat/330300-spain`. Nothing pushed, no PR.

## Findings carried over from earlier runs (not re-probed)
- CNIG Centro de Descargas: no public search API; download form is guarded (honeypot + `nav_signature`
  human check). The adapter does not bypass it (see `sources/pnoa.py`).
- IDEIB `space:ADMBARRIOS`: HTTP 403 from this host (re-checked once, 2026-12-11); IDE Palma geoportal times out.
- Catastro ATOM works but its TLS chain is incomplete → `verify=False` for that one host (METHOD.md).
- Pilot CHM / outputs in `data/interim/palma_*`, `data/outputs/palma_*` are from a SYNTHETIC LAZ — plumbing only.

## P0/P1 — environment, adapters, `stage` (done)
Measured with real data (`tree-canopy stage --city palma`, 21 s, `results/palma/stage_report.json`):
- Catastro: 250,852 buildingparts, 39,481 buildings. Catastro's own `numberOfDwellings` sums to **179,548**,
  so the 250,852 "dwellings" of the spec are building *parts*; rows stay per-part, with
  `dwellings_in_building` for weighting.
- OSM admin coverage over the 250,852 points: district (admin_level 9, 5 polys) **99.98 %**;
  barri-level (place=suburb|neighbourhood, 31 polys in municipality; no admin_level=10 exists for Palma)
  **17.57 %** → below the 95 % gate, so fallbacks were tried: IDEIB WFS 403, local-file provider has no file.
  Result: aggregation tier = OSM districts (`tier=district_fallback`, 99.98 %); partial OSM barris kept in
  `admin_partial_neighbourhood.parquet`. **BLOCKED for true ~89 barris**: drop the Ajuntament de Palma barris layer at
  `data/raw/admin/palma_barris.gpkg` (file provider already configured) and re-run `stage --force`.
- PNOA: 89 tiles of 2 km needed for the municipality footprint + halo (462-4378 … 498-4338), planning estimate
  ~21.7 GB (<150 GB cap). `data/raw/pnoa/palma/` is empty. **BLOCKED — MANUAL EXPORT REQUIRED:** export the CNIG
  "descarga múltiple" list for LIDA3_NPC03 and save as `data/raw/pnoa/palma/manifest.csv` (or put the LAZ files in
  that folder). Everything else continues without it.

## P0 — pytest skeleton + synthetic city (done)
`tests/synthetic_city.py` builds a 1 km city (LAZ 1.4, Catastro GML, OSM PBF, config) in a temp root; `pytest` = 9 passed (~21 s):
config strictness, LOS unit test, stage→chm→itd→rule→publish end to end (7/7 planted trees found; building with a 4-tree cluster
`has_3`, isolated one not), idempotent reruns (cached PNOA receipt, skipped CHM tile), per-tile `forget`, new-city config builder,
admin failure message, PNOA manifest parser, and an AST check that no executable code mentions a city name.
Legacy synthetic-LAZ artifacts moved to `data/legacy_synthetic/` (gitignored) so nothing synthetic sits in `data/outputs/`.

## P2/P3 — chm + itd (code done, verified on the SYNTHETIC fixture only; Palma BLOCKED on PNOA)
`chm.py` (PDAL HAG with halo, COG per tile, VRT, per-tile receipts/failure isolation, `--workers`), `itd.py` (smooth → maxima → watershed).
Not run on real data: no LiDAR. ITD calibration against real crown-area distributions is therefore NOT done (METHOD.md).
Performance budget (≤ 12 h whole chain) is unmeasured.

## P4 — indicators
- **Rule 300: computed for real on all 250,852 Palma building parts** (`tree-canopy rule --city palma`, ~3 s):
  239,386 valued, 11,466 excluded `no_network`; 51.6 % of parts / **60.2 % dwelling-weighted** within 300 m of a ≥300 m² OSM park;
  median walk 268 m. Green definition is strict (METHOD.md); entrance proxy is optimistic, node snapping pessimistic.
- Rule 3 and Rule 30: implemented and tested on the fixture; **BLOCKED for Palma** (no CHM). Output columns are NA with status
  `blocked_no_lidar`; nothing was imputed.

## P5 — aggregate + publish (done for what is computable)
`data/outputs/palma/`: dwellings.geoparquet (250,852 rows, spec columns + status/weight), barris.* (tier = districts, 5 units),
districts.*, city.csv, coverage.md, map.html (offline; opened in a browser, switch works, rule-3/30 greyed as no data).
Rollup `n_dwellings_declared` = 179,548 = Catastro's own total (a first version double-counted parts; fixed via `dwelling_weight`).

## P6 — generality proof
`tree-canopy new-city "Banyalbufar"` → `configs/cities/banyalbufar.yaml` (live Nominatim + Catastro ATOM → code 07007). `stage` + `rule` ran
on REAL data on config alone: 1,608 parts / 652 buildings, rule 300 valued for 1,603. It needed ONE boundary fix (tier
`municipality_only`, now a config switch) — see `docs/ADD-A-CITY.md`. Its chm/itd/rule3/rule30 are blocked on a manual PNOA export
exactly like Palma (14 tiles, ~3.4 GB est.). The full chain on config alone is proven only on the synthetic fixture city.

## Still blocked / needs the owner
1. PNOA manifest export (CNIG, manual) for palma (89 tiles) — unblocks chm, itd, rule 3, rule 30, and ITD calibration.
2. Palma barris layer (≈89) → `data/raw/admin/palma_barris.gpkg`; otherwise results stay at 5-district granularity.
3. `pnoa_tile_size_m`/`pnoa_est_tile_mb` unverified until a real manifest is seen.
