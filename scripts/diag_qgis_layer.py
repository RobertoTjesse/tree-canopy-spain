"""Render one layer alone to separate a styling bug from a z-order bug."""
import sys
from pathlib import Path

from qgis.core import QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor

base = Path(__file__).resolve().parents[1] / "data/qgis/palma"
app = QgsApplication([], False)
app.initQgis()
project = QgsProject.instance()
project.read(str(base / "palma_330300.qgz"))

target = next(l for l in project.mapLayers().values() if l.name().startswith("Rule 3"))
print("layer:", target.name(), "valid:", target.isValid(), "features:", target.featureCount())
r = target.renderer()
print("renderer:", r.type(), "attr:", getattr(r, "classAttribute", "n/a"))
print("categories:", [(c.value(), c.label()) for c in r.categories()][:3])

settings = QgsMapSettings()
settings.setLayers([target])
settings.setDestinationCrs(project.crs())
settings.setExtent(project.viewSettings().defaultViewExtent())
settings.setOutputSize(QSize(1600, 1200))
settings.setBackgroundColor(QColor("#ffffff"))
job = QgsMapRendererParallelJob(settings)
job.start()
job.waitForFinished()
out = base / "preview_dwellings_only.png"
job.renderedImage().save(str(out))
print("rendered:", out)
app.exitQgis()
