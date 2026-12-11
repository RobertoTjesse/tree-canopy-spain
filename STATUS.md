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
