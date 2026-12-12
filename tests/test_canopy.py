"""Canopy source adapters (no network): config gate, tiling maths, parsers, credential/manual failure messages."""

import numpy as np
import pytest
import rasterio
import yaml
from rasterio.transform import from_origin

from tree_canopy.config import CityConfig
from tree_canopy.sources import canopy as cn

PALMA_LIKE = {"bbox_wgs84": [2.55, 39.50, 2.78, 39.65]}


def _cfg(city_root, **over):
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    d.update(over)
    return CityConfig.model_validate(d)


def test_canopy_source_is_required_and_validated(city_root):
    d = yaml.safe_load((city_root / "configs/cities/fixtown.yaml").read_text())
    del d["canopy_source"]
    with pytest.raises(Exception, match="canopy_source"):
        CityConfig.model_validate(d)
    d["canopy_source"] = "landsat"
    with pytest.raises(Exception, match="canopy_source"):
        CityConfig.model_validate(d)


def test_quadkeys_and_worldcover_names_for_a_bbox(city_root):
    cfg = _cfg(city_root, epsg=25831, **PALMA_LIKE)
    assert "122000031" in cn.quadkeys(cfg)
    assert cn.worldcover_tile_names(cfg) == ["ESA_WorldCover_10m_2021_v200_N39E000_Map.tif"]


def test_tcd_without_keys_names_the_fix(city_root, monkeypatch):
    cfg = _cfg(city_root, canopy_source="tcd")
    monkeypatch.setattr(cn, "tcd_stac_items", lambda c, year=2024: [{"id": "CLMS_X", "assets": {}}])
    monkeypatch.delenv("CDSE_S3_ACCESS_KEY", raising=False)
    monkeypatch.delenv("CDSE_S3_SECRET_KEY", raising=False)
    with pytest.raises(cn.CredentialsRequired, match="CDSE_S3_ACCESS_KEY"):
        cn.fetch_tcd(cfg)


def test_mdsnv_manual_message_and_adoption(city_root):
    cfg = _cfg(city_root, canopy_source="mdsnv")
    with pytest.raises(cn.ManualFileRequired, match="modelo-digital-superficies-vegetacion-segunda-cobertura"):
        cn.fetch_mdsnv(cfg)
    f = cn.raw_dir(cfg) / "mdsnv" / "NDSM-VEGETACION-H31-0698-COB2.TIF"
    f.write_bytes(b"x")
    assert cn.fetch_mdsnv(cfg) == [f]


def test_mdsnv_page_parser():
    html = ('<tr class="fontSize08em row100"><td data-th="Nombre"><div>NDSM-VEGETACION-H31-0698-COB2.TIF</div></td>'
            '<td data-th="Formato"><div class="a">COG</div></td><td data-th="Fecha"><div class="b">2016</div></td>'
            '<a href="./detalleArchivo?sec=11626555"></a></tr>')
    r = cn.list_mdsnv_page(html)
    assert r == [{"file": "NDSM-VEGETACION-H31-0698-COB2.TIF", "huso": 31, "sheet": "0698", "cob": 2, "year": 2016,
                  "format": "COG", "detail_url": f"{cn.CNIG_BASE}/detalleArchivo?sec=11626555"}]


def test_cover_percent_thresholds_height_and_mosaics(city_root, tmp_path):
    cfg = _cfg(city_root, canopy_source="meta1m")
    thr = cfg.tuning.min_tree_height_m
    h = np.zeros((20, 20), "uint8")
    h[:, :10] = int(thr) + 3   # canopy
    h[5, 15] = int(thr) - 1    # below threshold -> not canopy
    srcs = []
    for i, x0 in enumerate((1000.0, 1010.0)):  # two adjacent tiles
        p = tmp_path / f"t{i}.tif"
        with rasterio.open(p, "w", driver="GTiff", height=20, width=10, count=1, dtype="uint8", crs=cfg.epsg,
                           transform=from_origin(x0, 2020.0, 1.0, 1.0)) as o:
            o.write(h[:, i * 10:(i + 1) * 10], 1)
        srcs.append(p)
    out = tmp_path / "cover.tif"
    cn._cover_percent(srcs, "meta1m", cfg, out, 1.0, (1000.0, 2000.0, 1020.0, 2020.0))
    with rasterio.open(out) as ds:
        a = ds.read(1)
    assert set(np.unique(a)) == {0, 100} and (a[:, :10] == 100).all() and (a[:, 10:] == 0).all()
