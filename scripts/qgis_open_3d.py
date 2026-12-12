"""Open the Palma 3D view with the LiDAR DSM as terrain (real roof relief, no imagery).

Run in QGIS:  Plugins -> Python Console, then

    exec(open('/Users/robertobeth/repos/tree-canopy-spain/scripts/qgis_open_3d.py').read())
    open_palma_3d()

Terrain = raster/terrain_dsm.tif: the absolute DSM (ground DTM + height above ground), so slanted
roofs, terraces and crowns are in the surface itself. No orthophoto, nothing draped over the result
layers. The project is saved afterwards, so the 3D view persists.

QGIS 3.44 terrain API: QgsDemTerrainSettings().setLayer(raster) -> Qgs3DMapSettings.setTerrainSettings().
"""

from __future__ import annotations

import json
from pathlib import Path


def open_palma_3d(vertical_scale: float = 1.5, save: bool = True):
    from qgis._3d import QgsDemTerrainSettings
    from qgis.core import QgsProject, QgsRasterLayer, QgsRectangle
    from qgis.utils import iface

    project = QgsProject.instance()
    if not project.fileName():
        raise RuntimeError("open palma_330300.qgz first")
    base = Path(project.fileName()).parent

    dsm_path = base / "raster" / "terrain_dsm.tif"
    if not dsm_path.exists():
        raise FileNotFoundError(f"{dsm_path} missing — export the terrain COG first")

    dsm = next(iter(project.mapLayersByName("DSM (3D terrain)")), None)
    if dsm is None:
        dsm = QgsRasterLayer(str(dsm_path), "DSM (3D terrain)", "gdal")
        if not dsm.isValid():
            raise RuntimeError("terrain raster did not load")
        project.addMapLayer(dsm, False)
        root = project.layerTreeRoot()
        group = root.findGroup("3D (real roofs)") or root.addGroup("3D (real roofs)")
        group.addLayer(dsm)
        group.findLayer(dsm.id()).setItemVisibilityChecked(False)  # terrain source, not a paint layer

    canvas = iface.createNewMapCanvas3D("Palma 3D")
    settings = canvas.mapSettings()

    terrain = QgsDemTerrainSettings()
    terrain.setLayer(dsm)
    terrain.setVerticalScale(vertical_scale)
    settings.setTerrainSettings(terrain)
    settings.setTerrainVerticalScale(vertical_scale)
    settings.setTerrainShadingEnabled(True)

    focus = base / "focus_bbox.json"
    if focus.exists():
        f = json.loads(focus.read_text())
        settings.setExtent(QgsRectangle(f["xmin"], f["ymin"], f["xmax"], f["ymax"]))

    canvas.refresh()
    if save:
        project.write(project.fileName())
        print(f"saved with the 3D view: {project.fileName()}")
    print(f"3D ready — terrain {dsm.name()}, vertical scale {vertical_scale}x")
    return canvas


if __name__ == "__main__":
    print(__doc__)
