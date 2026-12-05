# Tree Canopy Spain: Palma de Mallorca Pilot

Urban tree canopy, crown area, and height mapping for **Palma de Mallorca (Balearic Islands, Spain)** using PNOA LiDAR (0.5–4 pts/m²), Catastro building masks, and OpenStreetMap.

## Target Region Specs (Palma de Mallorca)
- **CRS / Projection**: `EPSG:25831` (ETRS89 / UTM Zone 31N)
- **Primary Data Sources**:
  - IGN PNOA LiDAR 2ª/3ª Cobertura (LAZ format)
  - Catastro ATOM Building (`BU`) vector footprints
  - OSM Geofabrik Balearic Islands extract (`natural=tree`, `landuse=*`, `leisure=park`)

## Pipeline Architecture
1. **Staging**: Download PNOA tile manifest, Catastro ATOM buildings, and OSM extract for Palma.
2. **LiDAR CHM Generation**: PDAL HAG Delaunay interpolation (0.5m / 1.0m resolution based on point density).
3. **Building & Water Exclusion**: Buffer Catastro building polygons (+0.75m) and mask rooftop false positives.
4. **Individual Tree Detection (ITD)**: WhiteboxTools Local Maxima + Watershed crown segmentation.
5. **Output Artifacts**:
   - `palma_trees_points.parquet` (GeoParquet 1.1)
   - `palma_trees_crowns.parquet` (GeoParquet 1.1)
   - `palma_chm_05m.cog.tif` (Cloud-Optimized GeoTIFF)
   - `palma_trees.pmtiles` (Static vector map tiles)

## Usage
```bash
python -m tree_canopy.cli stage --city palma
python -m tree_canopy.cli ingest --city palma
python -m tree_canopy.cli run --city palma
```
