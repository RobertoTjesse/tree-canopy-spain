"""Fetch Palma municipal district boundaries (barris) from IDE Palma WFS."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import httpx

IDE_PALMA_WFS_URLS = (
    "https://geoportal.palma.es/geoserver/space/ows",
    "https://geoportal.palma.cat/geoserver/space/ows",
    "https://geoportal.palma.cat/geoserver/space/wfs",
)


def fetch_palma_barris(
    output_parquet: Path,
    *,
    layer: str = "space:ADMBARRIOS",
    epsg: int = 25831,
) -> Path:
    """Download Palma barris polygons via OGC WFS and save as GeoParquet in EPSG:25831."""
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": layer,
        "outputFormat": "application/json",
        "srsName": f"EPSG:{epsg}",
    }
    last_err: Exception | None = None
    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        for url in IDE_PALMA_WFS_URLS:
            try:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" not in ctype:
                    raise ValueError(f"Unexpected content-type {ctype!r} from {url}")
                tmp_geojson = output_parquet.with_suffix(".geojson")
                tmp_geojson.parent.mkdir(parents=True, exist_ok=True)
                tmp_geojson.write_bytes(resp.content)
                gdf = gpd.read_file(tmp_geojson)
                tmp_geojson.unlink(missing_ok=True)
                if gdf.crs is None:
                    gdf = gdf.set_crs(epsg=epsg)
                elif gdf.crs.to_epsg() != epsg:
                    gdf = gdf.to_crs(epsg=epsg)
                gdf.to_parquet(output_parquet, index=False)
                return output_parquet
            except Exception as exc:
                last_err = exc
    raise RuntimeError(f"Failed to fetch WFS layer {layer}: {last_err}") from last_err
