"""CLI: tree-canopy stage|chm|itd|rule|publish --city <slug> [--force] [--workers N]; new-city."""

from __future__ import annotations

from typing import Optional

import typer

from .config import load_city_config

app = typer.Typer(help="Reusable 3-30-300 pipeline: one Spanish municipality per run.", no_args_is_help=True)


@app.callback()
def _main() -> None:
    """One municipality per run; every verb is resumable and idempotent."""


City = typer.Option(..., "--city", help="slug of configs/cities/<slug>.yaml")
Force = typer.Option(False, "--force", help="recompute (stage-wide, or only --tile keys where noted)")
Workers = typer.Option(1, "--workers", min=1, help="parallel independent tiles")
Tile = typer.Option(None, "--tile", help="restrict to these tile keys (e.g. 470-4380); --force then only affects them")


@app.command()
def stage(city: str = City, force: bool = Force) -> None:
    """Fetch/clip Catastro, OSM, admin polygons and resolve PNOA tiles."""
    from .stage import stage as run
    run(load_city_config(city), force=force, log=typer.echo)


@app.command()
def chm(city: str = City, force: bool = Force, workers: int = Workers, tile: Optional[list[str]] = Tile) -> None:
    """Tiled canopy-height + obstruction rasters (PDAL HAG, COG per tile, VRT)."""
    from .chm import run_chm
    r = run_chm(load_city_config(city), workers=workers, force=force, only=tile, log=typer.echo)
    typer.echo(f"chm: {len(r['done'])} done, {len(r['skipped'])} skipped, {len(r['failed'])} failed")
    raise typer.Exit(1 if r["failed"] else 0)


@app.command()
def itd(city: str = City, force: bool = Force, workers: int = Workers, tile: Optional[list[str]] = Tile) -> None:
    """Individual tree detection per tile."""
    from .itd import run_itd
    r = run_itd(load_city_config(city), workers=workers, force=force, only=tile, log=typer.echo)
    typer.echo(f"itd: {len(r['done'])} done, {len(r['skipped'])} skipped, {len(r['failed'])} failed")
    raise typer.Exit(1 if r["failed"] else 0)


@app.command()
def canopy(city: str = City, force: bool = Force) -> None:
    """Fetch the LiDAR-free canopy source named by canopy_source and build the rule-30 canopy/land grids."""
    from .sources import canopy as cn
    try:
        cn.build(load_city_config(city), force=force, log=typer.echo)
    except (cn.CredentialsRequired, cn.ManualFileRequired) as e:
        typer.echo(f"canopy: {e}", err=True)
        raise typer.Exit(2)


@app.command()
def rule(city: str = City) -> None:
    """Rules 3 / 30 / 300 per dwelling, then barri/district/city rollups + coverage.md."""
    from .rule import run_rule
    run_rule(load_city_config(city), log=typer.echo)


@app.command()
def publish(city: str = City) -> None:
    """Write the offline map.html."""
    from pathlib import Path

    from .config import repo_root
    from .publish import publish as pub
    m = repo_root() / "METHOD.md"
    typer.echo(pub(load_city_config(city), m.read_text(encoding="utf-8") if m.exists() else ""))


@app.command("new-city")
def new_city_cmd(name: str = typer.Argument(..., help="municipality name, e.g. 'Banyalbufar'")) -> None:
    """Geocode a municipality and write a filled configs/cities/<slug>.yaml for review."""
    from .newcity import new_city
    typer.echo(str(new_city(name)))


if __name__ == "__main__":
    app()
