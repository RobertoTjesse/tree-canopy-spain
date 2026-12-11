"""CLI entrypoint for tree-canopy-spain."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .barris import fetch_palma_barris
from .chm_itd import run_pilot_tile
from .cnig import download_cnig_tiles, parse_cnig_manifest_csv, validate_las14_header
from .config import load_city_config

app = typer.Typer(help="Urban tree canopy mapping pipeline for Spain (PNOA LIDA3 + Catastro + OSM).")


@app.command()
def stage(
    city: str = typer.Option("palma", help="City slug matching configs/cities/<city>.yaml"),
    fetch_barris: bool = typer.Option(True, help="Fetch municipal barris polygons via IDE WFS"),
) -> None:
    """Stage auxiliary layers (barris WFS boundaries) and verify staged directories."""
    cfg = load_city_config(city)
    cfg.raw_pnoa_dir.mkdir(parents=True, exist_ok=True)
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    typer.echo(f"Config loaded: {cfg.display_name} ({cfg.pnoa_coverage}, EPSG:{cfg.epsg}, CHM {cfg.chm_resolution_m}m)")

    if fetch_barris and city == "palma":
        out = cfg.interim_dir / "palma_barris.parquet"
        path = fetch_palma_barris(out, layer=cfg.wfs_barris_layer, epsg=cfg.epsg)
        typer.echo(f"Saved barris boundaries -> {path}")


@app.command()
def ingest(
    city: str = typer.Option("palma", help="City slug"),
    manifest: Path = typer.Option(..., exists=True, help="CNIG LIDA3 CSV manifest with secuencialDescDir"),
    pilot_only: bool = typer.Option(True, help="Only download pilot_tiles listed in city config"),
) -> None:
    """Rate-limited download + SHA-256 + LAS 1.4 Format 8 validation of PNOA LIDA3 tiles."""
    cfg = load_city_config(city)
    entries = parse_cnig_manifest_csv(manifest)
    only_keys = set(cfg.pilot_tiles) if pilot_only else None
    receipts = download_cnig_tiles(
        entries,
        cfg.raw_pnoa_dir,
        min_delay_s=cfg.cnig_min_delay_s,
        max_bytes=cfg.cnig_max_tile_bytes,
        only_tile_keys=only_keys,
    )
    typer.echo(json.dumps(receipts, indent=2))


@app.command()
def verify(
    city: str = typer.Option("palma", help="City slug"),
) -> None:
    """Validate LAS 1.4 Format 8 headers on all staged LAZ tiles for a city."""
    cfg = load_city_config(city)
    laz_files = sorted(cfg.raw_pnoa_dir.glob("*.la[sz]"))
    if not laz_files:
        typer.echo(f"No LAZ/LAS files found in {cfg.raw_pnoa_dir}")
        raise typer.Exit(code=1)
    for fp in laz_files:
        hdr = validate_las14_header(fp)
        typer.echo(
            f"OK {fp.name}: LAS {hdr.version_major}.{hdr.version_minor} "
            f"PDRF={hdr.point_format} compressed={hdr.is_compressed} points={hdr.point_count:,}"
        )


@app.command()
def run(
    city: str = typer.Option("palma", help="City slug"),
    tile: Optional[Path] = typer.Option(None, help="Single LAZ tile path (defaults to all staged tiles)"),
    buildings: Optional[Path] = typer.Option(None, help="Override Catastro buildings GeoParquet path"),
    min_ndvi: Optional[float] = typer.Option(None, help="Optional NIR/Red NDVI vegetation threshold"),
) -> None:
    """Run 0.5 m CHM + ITD watershed pipeline with Catastro building masking."""
    cfg = load_city_config(city)
    bldg_path = buildings or (cfg.interim_dir / f"{city}_buildings.parquet")
    tiles = [tile] if tile else sorted(cfg.raw_pnoa_dir.glob("*.la[sz]"))
    if not tiles:
        typer.echo(f"No LAZ tiles found in {cfg.raw_pnoa_dir}. Run `ingest` first.")
        raise typer.Exit(code=1)

    results = []
    for laz_path in tiles:
        res = run_pilot_tile(laz_path, cfg, buildings_parquet=bldg_path, min_ndvi=min_ndvi)
        results.append(res)
    typer.echo(json.dumps(results, indent=2))


if __name__ == "__main__":
    app()
