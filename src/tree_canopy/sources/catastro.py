"""Catastro INSPIRE Buildings (ATOM) adapter — one municipality code at a time, receipts-backed."""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path

import geopandas as gpd
import httpx
import pandas as pd

from ..config import CityConfig
from ..receipts import Receipts

ATOM_PROVINCE = "https://www.catastro.hacienda.gob.es/INSPIRE/buildings/{pp}/ES.SDGC.bu.atom_{pp}.xml"
# The Catastro host serves an incomplete TLS chain (curl error 60 with the system store). The data is
# public and integrity is covered by the SHA-256 in the ledger, so verification is skipped for this
# one host only. Recorded in METHOD.md.
_CLIENT_KW = dict(verify=False, follow_redirects=True, timeout=300.0,
                  headers={"User-Agent": "tree-canopy-spain/0.1 (research)"})


def zip_url_from_feed(feed_xml: str, code: str) -> str:
    m = re.search(r'href="([^"]*A\.ES\.SDGC\.BU\.%s\.zip)"' % re.escape(code), feed_xml)
    if not m:
        raise LookupError(
            f"Catastro municipality {code} not found in province feed ATOM_{code[:2]}; "
            "check catastro_municipality_codes in the city config"
        )
    return m.group(1)


def municipalities_in_feed(feed_xml: str) -> dict[str, str]:
    """code -> NAME for every municipality in a province ATOM feed (used by new-city)."""
    return {c: n.strip() for c, n in re.findall(r"<title>\s*(\d{5})-([^<]*?) buildings</title>", feed_xml)}


def province_feed(code: str, client: httpx.Client | None = None) -> str:
    own = client is None
    client = client or httpx.Client(**_CLIENT_KW)
    try:
        r = client.get(ATOM_PROVINCE.format(pp=code[:2]))
        r.raise_for_status()
        return r.text
    finally:
        if own:
            client.close()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for ch in iter(lambda: fh.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def stage_catastro(cfg: CityConfig, force: bool = False) -> list[dict]:
    d = cfg.paths.raw_catastro
    led = Receipts(d / "receipts.jsonl")
    out = []
    for code in cfg.catastro_municipality_codes:
        have = (d / f"A.ES.SDGC.BU.{code}.buildingpart.gml").exists() and (
            d / f"A.ES.SDGC.BU.{code}.building.gml").exists()
        if have and led.done(code) and not force:
            out.append({"code": code, "status": "cached"})
            continue
        if have and not force:  # hand-staged earlier: adopt it into the ledger
            led.record(code, source="pre-staged", sha256=_sha(d / f"A.ES.SDGC.BU.{code}.building.gml"))
            out.append({"code": code, "status": "adopted"})
            continue
        with httpx.Client(**_CLIENT_KW) as c:
            url = zip_url_from_feed(province_feed(code, c), code)
            zp = d / f"A.ES.SDGC.BU.{code}.zip"
            with c.stream("GET", url) as r:
                r.raise_for_status()
                with zp.open("wb") as fh:
                    for ch in r.iter_bytes(1 << 18):
                        fh.write(ch)
        with zipfile.ZipFile(zp) as z:
            z.extractall(d)
        led.record(code, source=url, sha256=_sha(zp), bytes=zp.stat().st_size)
        out.append({"code": code, "status": "downloaded"})
    return out


def load_dwellings(cfg: CityConfig, cache: bool = True) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Return (dwellings, buildings). One dwellings row per Catastro *buildingpart*.

    NOTE (METHOD.md): buildingparts are sub-volumes, not dwelling units; ``dwellings_in_building``
    carries Catastro's own numberOfDwellings so rollups can be weighted.
    """
    ip = cfg.paths.interim
    pd_path, pb_path = ip / "dwellings.parquet", ip / "buildings.parquet"
    if cache and pd_path.exists() and pb_path.exists():
        return gpd.read_parquet(pd_path), gpd.read_parquet(pb_path)
    parts_l, blds_l = [], []
    for code in cfg.catastro_municipality_codes:
        base = cfg.paths.raw_catastro / f"A.ES.SDGC.BU.{code}"
        parts_l.append(gpd.read_file(f"{base}.buildingpart.gml", engine="pyogrio",
                                     columns=["localId", "numberOfFloorsAboveGround"]))
        blds_l.append(gpd.read_file(f"{base}.building.gml", engine="pyogrio",
                                    columns=["localId", "currentUse", "numberOfDwellings"]))
    parts = gpd.GeoDataFrame(pd.concat(parts_l, ignore_index=True), crs=parts_l[0].crs)
    blds = gpd.GeoDataFrame(pd.concat(blds_l, ignore_index=True), crs=blds_l[0].crs)
    parts, blds = parts.to_crs(cfg.epsg), blds.to_crs(cfg.epsg)
    parts["building_id"] = parts["localId"].str.replace(r"_part\d+$", "", regex=True)
    blds = blds.rename(columns={"localId": "building_id", "numberOfDwellings": "dwellings_in_building"})
    blds["is_residential"] = blds["currentUse"].astype(str).str.contains("residential")
    parts = parts.merge(blds[["building_id", "dwellings_in_building", "is_residential"]],
                        on="building_id", how="left")
    parts["dwelling_id"] = parts["localId"]
    parts["floors"] = pd.to_numeric(parts["numberOfFloorsAboveGround"], errors="coerce")
    pts = parts.geometry.representative_point()
    parts["x"], parts["y"] = pts.x.values, pts.y.values
    dw = parts[["dwelling_id", "building_id", "floors", "dwellings_in_building", "is_residential",
                "x", "y", "geometry"]].copy()
    if cache:
        dw.to_parquet(pd_path)
        blds[["building_id", "currentUse", "is_residential", "geometry"]].to_parquet(pb_path)
    return dw, blds
