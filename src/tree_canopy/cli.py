"""CLI: tree-canopy stage|chm|itd|rule|publish --city <slug> [--force] [--workers N]; new-city."""

from __future__ import annotations

import typer

from .config import load_city_config

app = typer.Typer(help="Reusable 3-30-300 pipeline: one Spanish municipality per run.", no_args_is_help=True)

@app.callback()
def _main() -> None:
    """One municipality per run; every verb is resumable and idempotent."""


City = typer.Option(..., "--city", help="slug of configs/cities/<slug>.yaml")
Force = typer.Option(False, "--force", help="recompute (see each stage for granularity)")
Workers = typer.Option(1, "--workers", min=1, help="parallel independent tiles")


@app.command()
def stage(city: str = City, force: bool = Force) -> None:
    """Fetch/clip Catastro, OSM, admin polygons and resolve PNOA tiles."""
    from .stage import stage as run
    run(load_city_config(city), force=force, log=typer.echo)


if __name__ == "__main__":
    app()
