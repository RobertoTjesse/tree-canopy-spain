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
