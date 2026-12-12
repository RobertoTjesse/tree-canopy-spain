"""City configuration and per-city paths.

Every city-varying fact lives in ``configs/cities/<slug>.yaml``. The models forbid unknown keys and
define NO defaults for city-varying fields, so a missing key fails loudly at load time instead of
silently inheriting another city's value.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


def repo_root() -> Path:
    return Path(os.environ.get("TREE_CANOPY_ROOT", Path(__file__).resolve().parents[2]))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AdminProvider(_Strict):
    """One way to obtain a polygon layer. ``kind`` is osm | wfs | file."""

    kind: str
    url: str | None = None  # wfs
    layer: str | None = None  # wfs typeName, or OGR layer for file
    path: str | None = None  # file (relative to repo root or absolute)
    id_field: str | None = None
    name_field: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "AdminProvider":
        if self.kind not in {"osm", "wfs", "file"}:
            raise ValueError(f"admin provider kind must be osm|wfs|file, got {self.kind!r}")
        if self.kind == "wfs" and not (self.url and self.layer):
            raise ValueError("wfs admin provider needs url and layer")
        if self.kind == "file" and not self.path:
            raise ValueError("file admin provider needs path")
        return self


class AdminLevels(_Strict):
    municipality_osm_name: str  # name= of the admin_level=8 relation in OSM
    municipality_osm_level: int
    district_osm_level: int | None  # None: city has no district tier
    neighbourhood_osm_levels: list[int]  # boundary=administrative levels counted as barri
    neighbourhood_osm_places: list[str]  # place=* polygons counted as barri
    neighbourhood_providers: list[AdminProvider]  # tried in order, first >= min_coverage wins
    min_coverage: float = Field(ge=0, le=1)
    # True: when neither a neighbourhood nor a district layer reaches min_coverage, aggregate the whole municipality
    # as ONE unit (small towns). False: fail loudly naming what is missing.
    fallback_to_municipality: bool


class Tuning(_Strict):
    chm_resolution_m: float
    obstruction_resolution_m: float
    min_tree_height_m: float
    max_tree_height_m: float
    mask_buffer_m: float
    halo_m: float
    veg_classes: list[int]
    ground_classes: list[int]
    exclude_classes: list[int]
    itd_sigma_m: float
    itd_min_distance_m: float
    canopy_grid_m: float
    canopy_radius_m: float
    min_disc_land_ratio: float
    rule3_radius_m: float
    rule3_min_trees: int
    rule3_target_height_m: float
    rule3_fallback_observer_m: float
    rule3_max_plausible_height_m: float
    rule30_threshold_pct: float
    green_min_area_m2: float
    green_walk_max_m: float
    snap_max_m: float


class CityConfig(_Strict):
    slug: str
    display_name: str
    region: str
    epsg: int
    bbox_wgs84: tuple[float, float, float, float]
    catastro_municipality_codes: list[str]
    admin_levels: AdminLevels
    canopy_source: Literal["meta1m", "tcd", "mdsnv", "worldcover", "chm"]
    pnoa_coverage: str
    pnoa_tile_size_m: int
    pnoa_est_tile_mb: float
    pnoa_tile_keys: list[str] | None = None
    pnoa_manifest_url: str | None = None
    osm_extract_url: str
    osm_clip_categories: list[str]
    tuning: Tuning
    attribution: str

    @model_validator(mode="after")
    def _check(self) -> "CityConfig":
        if not self.pnoa_tile_keys and not self.pnoa_manifest_url:
            # Allowed: tile keys are then derived from bbox/footprint and the manifest must be
            # supplied by hand-export. Explicit empty-string marker keeps this deliberate.
            pass
        w, s, e, n = self.bbox_wgs84
        if not (w < e and s < n):
            raise ValueError(f"bbox_wgs84 must be (west, south, east, north); got {self.bbox_wgs84}")
        if not self.slug.replace("_", "").isalnum() or self.slug != self.slug.lower():
            raise ValueError("slug must be lowercase alphanumeric/underscore")
        return self

    @property
    def paths(self) -> "CityPaths":
        return CityPaths(self.slug)


class CityPaths:
    """All filesystem locations for one city — nothing is shared between cities."""

    def __init__(self, slug: str, root: Path | None = None):
        self.slug = slug
        self.root = root or repo_root()

    def _d(self, *parts: str) -> Path:
        p = self.root.joinpath(*parts)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def raw_pnoa(self) -> Path: return self._d("data", "raw", "pnoa", self.slug)
    @property
    def raw_catastro(self) -> Path: return self._d("data", "raw", "catastro", self.slug)
    @property
    def raw_osm(self) -> Path: return self._d("data", "raw", "osm")  # extracts are regional, shared
    @property
    def interim(self) -> Path: return self._d("data", "interim", self.slug)
    @property
    def chm(self) -> Path: return self._d("data", "interim", self.slug, "chm")
    @property
    def itd(self) -> Path: return self._d("data", "interim", self.slug, "itd")
    @property
    def outputs(self) -> Path: return self._d("data", "outputs", self.slug)
    @property
    def results(self) -> Path: return self._d("results", self.slug)
    @property
    def status_file(self) -> Path: return self.root / "STATUS.md"


def load_city_config(slug: str, config_dir: Path | None = None) -> CityConfig:
    base = config_dir or (repo_root() / "configs" / "cities")
    path = base / f"{slug}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"City config not found: {path}")
    cfg = CityConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if cfg.slug != slug:
        raise ValueError(f"{path.name}: slug {cfg.slug!r} does not match filename")
    return cfg
