# tree-canopy-spain

Reusable 3-30-300 pipeline for Spanish cities (PNOA LiDAR + Catastro + OSM), **one municipality per run**.
City facts live in `configs/cities/<slug>.yaml`; nothing city-specific is in code. Palma de Mallorca is instance #1.

    uv venv --python 3.11 && uv pip install -e '.[dev]'    # also needs system pdal + gdal
    tree-canopy stage|chm|itd|rule|publish --city <slug> [--force] [--workers N]
    tree-canopy new-city "<municipality>"
    pytest

See `docs/ADD-A-CITY.md`, `METHOD.md` (every assumption and its direction), `STATUS.md` (what is verified/blocked).
