# Adding a Spanish city

One municipality per run. A new city is a config file plus the stage verbs — no code edits.

    tree-canopy new-city "Banyalbufar"            # geocodes, resolves Catastro code + Geofabrik extract, writes configs/cities/<slug>.yaml
    $EDITOR configs/cities/<slug>.yaml            # review: tile size, admin levels, fallback_to_municipality
    tree-canopy stage   --city <slug>             # Catastro ATOM zip, OSM clip, admin polygons (+coverage measured), PNOA tile list
    # manual, once per municipality: export the CNIG tile list (see below)
    tree-canopy stage   --city <slug>             # re-run: downloads/validates tiles via the receipts ledger
    tree-canopy chm     --city <slug> --workers 2
    tree-canopy itd     --city <slug> --workers 2
    tree-canopy rule    --city <slug>
    tree-canopy publish --city <slug>

Outputs: `data/outputs/<slug>/` (dwellings.geoparquet, barris.*, districts.*, city.csv, coverage.md, map.html).
Every verb is resumable; `--tile 470-4380 --force` redoes one tile only.

## The PNOA tile list (manual, once per municipality)
CNIG's download form is bot-guarded (honeypot + `nav_signature`); the pipeline does not bypass it. `stage` prints the needed tile keys.
In https://centrodedescargas.cnig.es → LiDAR → the coverage named in the config, pick those tiles, use "Descarga múltiple" and
save the file as `data/raw/pnoa/<slug>/manifest.csv` (CSV with a filename/nombre and url/enlace column, or a plain list of URLs),
or put the LAZ files into `data/raw/pnoa/<slug>/` yourself. `stage` validates LAS 1.4 headers and records SHA-256 in `receipts.jsonl`.

## What actually broke on city #2 (Banyalbufar, real Catastro + OSM data)
1. **No sub-municipal polygons in OSM** (barri coverage 2 %, no districts) → `stage` aborted. The boundary leaked: added
   `admin_levels.fallback_to_municipality`, which aggregates the whole municipality as one unit and says so (`tier=municipality_only`).
   Required key; `new-city` writes `true`, a big city should keep `false` so it fails loudly instead.
2. Catastro's server sends an incomplete TLS chain → the adapter skips verification for that one host (SHA-256 is recorded).
3. Nothing else needed code changes: Catastro code, region extract and EPSG were all derived by `new-city`.

## Known sharp edges
- `pnoa_tile_size_m` (2000) and `pnoa_est_tile_mb` (250) are unverified planning values until the first real manifest/tile is seen.
- `new-city` matches Nominatim → Catastro by normalised name and province = first 2 postcode digits; check the printed code.
- Admin tier "neighbourhood" needs polygons: add a `wfs` or `file` provider under `admin_levels.neighbourhood_providers`.
- Canary Islands use EPSG:4083 (guessed by latitude; untested) and may need another PNOA coverage name.
