"""new-city: geocode a municipality, resolve Catastro code + OSM extract, write a filled config for review."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import httpx
import yaml

from .config import CityConfig, repo_root
from .sources import catastro

GEOFABRIK = {
    "andalucía": "andalucia", "aragón": "aragon", "asturias": "asturias", "principado de asturias": "asturias",
    "cantabria": "cantabria", "castilla-la mancha": "castilla-la-mancha", "castilla y león": "castilla-y-leon",
    "catalunya": "cataluna", "cataluña": "cataluna", "ceuta": "ceuta", "extremadura": "extremadura",
    "galicia": "galicia", "illes balears": "islas-baleares", "islas baleares": "islas-baleares",
    "la rioja": "la-rioja", "comunidad de madrid": "madrid", "melilla": "melilla",
    "región de murcia": "murcia", "comunidad foral de navarra": "navarra", "navarra": "navarra",
    "euskadi": "pais-vasco", "país vasco": "pais-vasco", "comunitat valenciana": "valencia",
    "canarias": "canarias",
}
TUNING = dict(
    chm_resolution_m=0.5, obstruction_resolution_m=1.0, min_tree_height_m=2.0, max_tree_height_m=45.0,
    mask_buffer_m=0.75, halo_m=30.0, veg_classes=[3, 4, 5], ground_classes=[2], exclude_classes=[7, 12, 18],
    itd_sigma_m=0.75, itd_min_distance_m=2.0, canopy_grid_m=5.0, canopy_radius_m=500.0, min_disc_land_ratio=0.5,
    rule3_radius_m=30.0, rule3_min_trees=3, rule3_target_height_m=1.8, rule3_fallback_observer_m=1.7,
    rule3_max_plausible_height_m=35.0,
    rule30_threshold_pct=30.0, green_min_area_m2=300.0, green_walk_max_m=1500.0, snap_max_m=75.0)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", s).strip()


def slugify(s: str) -> str:
    return re.sub(r"\s+", "_", norm(s))


def epsg_for(lon: float, lat: float) -> int:
    if lat < 31:
        return 4083  # Canarias: REGCAN95 / UTM 28N
    return 25829 if lon < -6 else 25830 if lon < 0 else 25831


def geocode(name: str) -> dict:
    r = httpx.get("https://nominatim.openstreetmap.org/search", timeout=30,
                  headers={"User-Agent": "tree-canopy-spain/0.1"},
                  params={"q": name, "countrycodes": "es", "format": "jsonv2", "addressdetails": 1, "limit": 5,
                          "featuretype": "settlement"})
    r.raise_for_status()
    hits = [h for h in r.json() if h.get("category") == "boundary" or h.get("addresstype") in {"city", "town", "village", "municipality"}]
    if not hits:
        raise LookupError(f"Nominatim found no Spanish municipality for {name!r}")
    return hits[0]


def build_config(name: str, geo: dict, feed_xml: str, osm_level: int = 8) -> dict:
    addr = geo.get("address", {})
    pc = (addr.get("postcode") or "")[:2]
    muni_all = catastro.municipalities_in_feed(feed_xml)
    want = norm(geo.get("name") or name)
    code = next((c for c, n in muni_all.items() if norm(n) == want), None) or next(
        (c for c, n in muni_all.items() if want in norm(n) or norm(n) in want), None)
    if code is None:
        raise LookupError(f"Could not match {want!r} to a Catastro municipality (province {pc}); set catastro_municipality_codes by hand")
    s, n, w, e = (float(v) for v in geo["boundingbox"])
    region = addr.get("state") or addr.get("region") or ""
    gf = GEOFABRIK.get(region.lower())
    if gf is None:
        raise LookupError(f"No Geofabrik extract mapped for region {region!r}; set osm_extract_url by hand")
    lon, lat = (w + e) / 2, (s + n) / 2
    slug = slugify(geo.get("name") or name)
    return {
        "slug": slug, "display_name": geo.get("name") or name, "region": region, "epsg": epsg_for(lon, lat),
        "bbox_wgs84": [round(w, 4), round(s, 4), round(e, 4), round(n, 4)],
        "catastro_municipality_codes": [code],
        "admin_levels": {
            "municipality_osm_name": geo.get("name") or name, "municipality_osm_level": osm_level,
            "district_osm_level": None, "neighbourhood_osm_levels": [9, 10],
            "neighbourhood_osm_places": ["suburb", "neighbourhood", "quarter"],
            "min_coverage": 0.95, "fallback_to_municipality": True, "neighbourhood_providers": [{"kind": "osm"}],
        },
        "canopy_source": "meta1m", "pnoa_coverage": "LIDA3_NPC03", "pnoa_tile_size_m": 2000, "pnoa_est_tile_mb": 250,
        "pnoa_manifest_url": None,
        "osm_extract_url": f"https://download.geofabrik.de/europe/spain/{gf}-latest.osm.pbf",
        "osm_clip_categories": ["green", "water", "paths"],
        "tuning": dict(TUNING),
        "attribution": "Obra derivada de LiDAR-PNOA CC-BY 4.0 scne.es; Catastro INSPIRE; © OpenStreetMap contributors (ODbL)",
    }


def new_city(name: str, config_dir: Path | None = None, geocoder=geocode, feed_fetcher=catastro.province_feed) -> Path:
    geo = geocoder(name)
    pc = (geo.get("address", {}).get("postcode") or "00")[:2]
    cfg = build_config(name, geo, feed_fetcher(pc + "000"))
    CityConfig.model_validate(cfg)  # fail now, not at first stage
    out = (config_dir or repo_root() / "configs" / "cities") / f"{cfg['slug']}.yaml"
    if out.exists():
        raise FileExistsError(f"{out} exists; refusing to overwrite")
    out.write_text("# Generated by `tree-canopy new-city` — REVIEW before running (tile size, admin levels, region).\n"
                   + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out
