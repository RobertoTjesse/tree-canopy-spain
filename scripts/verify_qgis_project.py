"""Verify the Palma QGIS project: relative paths in the XML, live layers, and a rendered preview."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from qgis.core import QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor

base = Path(__file__).resolve().parents[1] / "data/qgis/palma"
qgz = base / "palma_330300.qgz"

app = QgsApplication([], False)
app.initQgis()

# 1. relative paths, read from the XML itself (layer.source() resolves them, so it lies)
with zipfile.ZipFile(qgz) as z:
    name = [n for n in z.namelist() if n.endswith(".qgs")][0]
    xml = z.read(name).decode("utf-8")
rel = xml.count("<datasource>./")
abs_left = xml.count(str(base))
print(f"datasources: {rel} relative, {abs_left} absolute")

# 2. layers load
project = QgsProject.instance()
if not project.read(str(qgz)):
    sys.exit("FATAL: project did not read")
bad = [lyr.name() for lyr in project.mapLayers().values() if not lyr.isValid()]
print(f"layers: {len(project.mapLayers())}, invalid: {bad or 'none'}, crs: {project.crs().authid()}")

# 3D views: get3DViews() is not exposed to Python, so read them from the XML
import re

blocks = re.findall(r"<mapViewDocks3D>(.*?)</mapViewDocks3D>", xml, re.S)
views = re.findall(r'<view name="([^"]+)"(.*?)</view>', blocks[0], re.S) if blocks else []
print(f"3D views in project: {len(views)} {[v[0] for v in views]}")
for vname, body in views:
    has_terrain = "<dem" in body or "terrain" in body.lower()
    print(f"  '{vname}': settings <qgis3d>={('<qgis3d' in body)}, terrain settings={has_terrain}, "
          f"{len(body)} chars")

# 3. what is visible on open. QgsMapSettings.setLayers() takes TOP-to-bottom order (first = topmost),
#    so pass the tree order as-is; reversing it paints the grey basemap over the result.
root = project.layerTreeRoot()
visible = [node.layer() for node in root.findLayers() if node.isVisible()]
print("visible on open:", [lyr.name() for lyr in visible])

# 4. render exactly that view
settings = QgsMapSettings()
settings.setLayers(visible)
settings.setDestinationCrs(project.crs())
view = project.viewSettings().defaultViewExtent()
settings.setExtent(view if not view.isNull() else visible[0].extent())
settings.setOutputSize(QSize(2400, 1800))
settings.setBackgroundColor(QColor("#ffffff"))
settings.setOutputDpi(96)

job = QgsMapRendererParallelJob(settings)
job.start()
job.waitForFinished()
out = base / "preview_rule3.png"
job.renderedImage().save(str(out))
print(f"rendered: {out} ({out.stat().st_size / 1e6:.1f} MB)")

app.exitQgis()
