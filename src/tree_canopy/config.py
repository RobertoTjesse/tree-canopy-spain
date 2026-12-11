"""City pipeline configuration models."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


REPO_ROOT = Path(__file__).resolve().parents[2]


class CityConfig(BaseModel):
    city: str
    display_name: str
    epsg: int = 25831
    bbox: tuple[float, float, float, float]
    catastro_municipality_code: str
    geofabrik_url: str
    pnoa_coverage: str = "LIDA3_NPC03"
    mtn50_sheet: str = "0698"
    pilot_tiles: list[str] = Field(default_factory=lambda: ["469-4380", "470-4380"])
    chm_resolution_m: float = 0.5
    chm_resolution_high_density: float = 0.5
    chm_resolution_low_density: float = 1.0
    min_tree_height_m: float = 2.0
    max_tree_height_m: float = 45.0
    building_mask_buffer_m: float = 0.75
    tile_halo_m: float = 30.0
    las_ground_classes: list[int] = Field(default_factory=lambda: [2])
    las_veg_classes: list[int] = Field(default_factory=lambda: [3, 4, 5])
    las_exclude_classes: list[int] = Field(
        default_factory=lambda: [6, 7, 12, 71, 72, 73, 74]
    )
    wfs_barris_layer: str = "space:ADMBARRIOS"
    attribution: str = "Obra derivada de LiDAR-PNOA-cob3 2022-2025 CC-BY 4.0 scne.es"
    cnig_min_delay_s: float = 1.5
    cnig_max_tile_bytes: int = 512 * 1024 * 1024
    engine: Literal["auto", "pdal", "python"] = "auto"

    @property
    def raw_pnoa_dir(self) -> Path:
        return REPO_ROOT / "data" / "raw" / "pnoa" / self.city

    @property
    def interim_dir(self) -> Path:
        return REPO_ROOT / "data" / "interim"

    @property
    def output_dir(self) -> Path:
        return REPO_ROOT / "data" / "outputs" / self.city


def load_city_config(city: str, config_dir: Path | None = None) -> CityConfig:
    base = config_dir or (REPO_ROOT / "configs" / "cities")
    path = base / f"{city}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"City config not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return CityConfig.model_validate(data)
