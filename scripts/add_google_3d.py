"""Add Google Photorealistic 3D Tiles (real slanted roofs) to the Palma project.

Run in QGIS:  Plugins -> Python Console, then

    exec(open('/Users/robertobeth/repos/tree-canopy-spain/scripts/add_google_3d.py').read())
    add_google_3d('YOUR_API_KEY')          # saves the project afterwards

Get a key at https://developers.google.com/maps/documentation/tile/cloud-setup (Maps Platform,
billing account required; there is a free monthly tier). The key stays in the project file, so
do not commit the saved .qgz to a public repo.

Licence note: Google's terms forbid caching or redistributing the tiles. Fine for your own viewing
and analysis; not something you can ship inside a delivered QGIS package. For a publishable surface
use the LiDAR-derived DSM instead (scripts/build_dsm.py), which is yours.
"""

from __future__ import annotations

GOOGLE_TILES = "https://tile.googleapis.com/v1/3dtiles/root.json?key={key}"


def add_google_3d(key: str, save: bool = True):
    from qgis.core import QgsProject, QgsTiledSceneLayer
    from qgis.utils import iface

    url = GOOGLE_TILES.format(key=key.strip())
    layer = QgsTiledSceneLayer(url, "Google Photorealistic 3D Tiles", "cesiumtiles")
    if not layer.isValid():
        print("layer invalid — check the API key and that the 3D Tiles API is enabled")
        return None

    project = QgsProject.instance()
    project.addMapLayer(layer, False)
    root = project.layerTreeRoot()
    group = root.findGroup("3D (real roofs)") or root.addGroup("3D (real roofs)")
    group.addLayer(layer)
    print(f"added: {layer.name()}  crs={layer.crs().authid()}")

    if save and project.fileName():
        project.write(project.fileName())
        print(f"saved: {project.fileName()}")

    print("Open View -> 3D Map Views -> New 3D Map View. Google tiles carry their own terrain, so "
          "turn OFF the project terrain (or set it to 'Flat') to avoid a double surface.")
    return layer


if __name__ == "__main__":
    print(__doc__)
