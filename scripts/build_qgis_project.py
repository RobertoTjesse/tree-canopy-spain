"""Build the Palma 3-30-300 QGIS project from the portable folder (relative paths).

Run with the QGIS interpreter:
  QT_QPA_PLATFORM=offscreen PYTHONHOME=/Applications/QGIS.app/Contents/Frameworks \
  PYTHONPATH=/Applications/QGIS.app/Contents/Frameworks/lib/python3.12/site-packages \
  QGIS_PREFIX_PATH=/Applications/QGIS.app/Contents/MacOS \
  /Applications/QGIS.app/Contents/MacOS/python3.12 scripts/build_qgis_project.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from qgis.PyQt.QtGui import QColor
from qgis.core import (
    Qgis, QgsApplication, QgsCategorizedSymbolRenderer, QgsColorRampShader,
    QgsCoordinateReferenceSystem, QgsFillSymbol, QgsGraduatedSymbolRenderer,
    QgsMarkerSymbol, QgsProject, QgsProperty, QgsRasterLayer, QgsRasterShader,
    QgsRendererCategory,
    QgsRendererRange, QgsSingleBandPseudoColorRenderer, QgsSingleSymbolRenderer, QgsSymbol,
    QgsVectorLayer,
)

BASE = Path(__file__).resolve().parents[1] / "data" / "qgis" / "palma"
VEC, RAS = BASE / "vector", BASE / "raster"
PROJECT = BASE / "palma_330300.qgz"
EPSG = 25831


def vec(layer: str, name: str, path: Path | None = None) -> QgsVectorLayer:
    path = path or (VEC / f"{layer}.gpkg")
    lyr = QgsVectorLayer(f"{path}|layername={layer}", name, "ogr")
    if not lyr.isValid():
        sys.exit(f"FATAL: {layer} did not load from {path}")
    return lyr


def fill(color: str, outline: str = "#606060", width: float = 0.15) -> QgsFillSymbol:
    if not outline:  # no outline: at building scale hairlines dominate and mud the fill colour
        return QgsFillSymbol.createSimple({"color": color, "outline_style": "no"})
    return QgsFillSymbol.createSimple({
        "color": color, "outline_color": outline, "outline_width": str(width),
        "outline_width_unit": "MM",
    })


def categorized(layer: QgsVectorLayer, field: str, specs) -> None:
    """Rule-based, not value-matched: QVariant category values are type-strict under Qt6 and
    silently fall through to the default symbol (a purple fill) even when the field looks right."""
    from qgis.core import QgsRuleBasedRenderer

    root = QgsRuleBasedRenderer.Rule(None)
    for value, label, color, outline, width in specs:
        rule = QgsRuleBasedRenderer.Rule(fill(color, outline, width))
        rule.setFilterExpression(f'"{field}" = {value}')
        rule.setLabel(label)
        root.appendChild(rule)
    layer.setRenderer(QgsRuleBasedRenderer(root))


def graduated(layer: QgsVectorLayer, field: str, specs) -> None:
    ranges = [QgsRendererRange(lo, hi, fill(c), lab) for lo, hi, lab, c in specs]
    layer.setRenderer(QgsGraduatedSymbolRenderer(field, ranges))


def setup_3d(buildings: QgsVectorLayer, trees: QgsVectorLayer) -> None:
    """Extrusion and crown cylinders, saved into the project XML (no GUI needed to author it)."""
    try:
        from qgis._3d import (
            QgsPhongMaterialSettings, QgsPoint3DSymbol, QgsPolygon3DSymbol, QgsVectorLayer3DRenderer,
        )
        from qgis.core import QgsAbstract3DSymbol

        # buildings: polygon extruded by the LiDAR-derived height_m, clamped to the terrain
        b3d = QgsPolygon3DSymbol()
        bmat = QgsPhongMaterialSettings()
        bmat.setDiffuse(QColor("#d6d2c8"))
        bmat.setAmbient(QColor("#4a4740"))
        b3d.setMaterialSettings(bmat)
        if hasattr(b3d, "setAltitudeClamping"):
            b3d.setAltitudeClamping(Qgis.AltitudeClamping.Terrain)
        bprops = b3d.dataDefinedProperties()
        bprops.setProperty(QgsAbstract3DSymbol.PropertyExtrusionHeight,
                           QgsProperty.fromExpression('coalesce("height_m", 6)'))
        b3d.setDataDefinedProperties(bprops)
        buildings.setRenderer3D(QgsVectorLayer3DRenderer(b3d))

        # trees: vertical cylinder whose height is the crown height
        t3d = QgsPoint3DSymbol()
        t3d.setShape(QgsPoint3DSymbol.Cylinder)
        tmat = QgsPhongMaterialSettings()
        tmat.setDiffuse(QColor("#3d7d3f"))
        t3d.setMaterialSettings(tmat)
        if hasattr(t3d, "setAltitudeClamping"):
            t3d.setAltitudeClamping(Qgis.AltitudeClamping.Terrain)
        tprops = t3d.dataDefinedProperties()
        tprops.setProperty(QgsAbstract3DSymbol.PropertyHeight,
                           QgsProperty.fromExpression('coalesce("height_m", 8)'))
        t3d.setDataDefinedProperties(tprops)
        trees.setRenderer3D(QgsVectorLayer3DRenderer(t3d))
        print("3D: buildings extruded by height_m on terrain, trees as height-scaled cylinders")
    except Exception as exc:  # noqa: BLE001 - 3D is optional; never break the 2D project
        print(f"WARN: 3D renderers skipped ({exc})")


def build_3d_view_xml(project, terrain, layers, extent, name="Palma 3D") -> str | None:
    """Serialise a 3D view with Qgs3DMapSettings::writeXml and wrap it the way QGIS stores views.

    QgsMapViewsManager.register3DViewSettings() is not exposed to Python, so the block is generated
    here and injected into <qgis> afterwards — schema comes from QGIS itself, not from guesswork.
    """
    try:
        from qgis._3d import Qgs3DMapSettings, QgsDemTerrainSettings
        from qgis.core import QgsReadWriteContext
        from qgis.PyQt.QtXml import QDomDocument
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: 3D view skipped ({exc})")
        return None

    settings = Qgs3DMapSettings()
    settings.setCrs(project.crs())
    settings.setExtent(extent)
    settings.setLayers(layers)
    settings.setBackgroundColor(QColor("#dce6ef"))
    if terrain is not None:
        t = QgsDemTerrainSettings()
        t.setLayer(terrain)
        t.setVerticalScale(1.5)
        settings.setTerrainSettings(t)
    settings.setTerrainVerticalScale(1.5)
    settings.setTerrainShadingEnabled(True)

    doc = QDomDocument()
    view = doc.createElement("view")
    view.setAttribute("name", name)
    view.appendChild(settings.writeXml(doc, QgsReadWriteContext()))
    doc.appendChild(view)
    xml = doc.toString()
    inner = xml[xml.index("<view"):xml.rindex("</view>") + len("</view>")]
    return f"<mapViewDocks3D>{inner}</mapViewDocks3D>"


def main() -> None:
    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem(f"EPSG:{EPSG}"))

    # --- basemap layers (bottom of the tree) ---------------------------------------------------
    water = vec("water", "Water")
    water.setRenderer(QgsSingleSymbolRenderer(fill("#b7d7e8", "#8ab6cc", 0.1)))
    woodland = vec("woodland", "Woodland (OSM)")
    woodland.setRenderer(QgsSingleSymbolRenderer(fill("#9ccb86", "#7fae6b", 0.1)))
    green = vec("green_areas", "Green areas (OSM)")
    green.setRenderer(QgsSingleSymbolRenderer(fill("#b7e0a8", "#88b878", 0.2)))
    paths = vec("paths", "Paths (OSM)")
    psym = QgsSymbol.defaultSymbol(paths.geometryType())
    psym.setColor(QColor("#a8a8a8"))
    psym.setWidth(0.3)
    paths.setRenderer(QgsSingleSymbolRenderer(psym))
    buildings = vec("buildings", "Buildings (Catastro + LiDAR height)")
    buildings.setRenderer(QgsSingleSymbolRenderer(fill("#d9d9d9", "#a0a0a0", 0.05)))

    # --- computed surface: number of trees visible ---------------------------------------------
    vis = QgsRasterLayer(str(RAS / "tree_visibility.tif"), "Trees visible (count, 30 m)", "gdal")
    if vis.isValid():
        stops = [
            (0, "#00000000", "no tree within 30 m"), (1, "#ffffb2aa", "1"),
            (2, "#fecc5caa", "2"), (3, "#fd8d3caa", "3"), (5, "#f03b20aa", "5"),
            (8, "#bd0026aa", "8+"),
        ]
        shader = QgsRasterShader()
        fn = QgsColorRampShader()
        fn.setColorRampType(QgsColorRampShader.Interpolated)
        fn.setColorRampItemList([
            QgsColorRampShader.ColorRampItem(float(v), QColor(c), lab) for v, c, lab in stops
        ])
        shader.setRasterShaderFunction(fn)
        vis.setRenderer(QgsSingleBandPseudoColorRenderer(vis.dataProvider(), 1, shader))
    else:
        print("WARN: visibility raster did not load")

    # --- three styling of the same dwellings table, one per indicator --------------------------
    dwellings = []
    for field, title, specs in (
        ("r3_class", "Rule 3 — ≥3 trees visible",
         [(2, "≥3 trees (pass)", "#1a9850", "", 0),
          (1, "<3 trees (fail)", "#e8642c", "", 0),
          (0, "no LiDAR coverage", "#c0c0c0", "", 0)]),
        ("r300_class", "Rule 300 — within 300 m of ≥300 m² green",
         [(2, "≤300 m (pass)", "#1a9850", "", 0),
          (1, ">300 m (fail)", "#d73027", "", 0),
          (0, "no network", "#c0c0c0", "", 0)]),
    ):
        lyr = vec("dwellings", title)
        categorized(lyr, field, specs)
        dwellings.append(lyr)

    canopy = vec("dwellings", "Rule 30 — canopy cover within 500 m")
    graduated(canopy, "canopy_pct_500m", [
        (0, 10, "0–10 %", "#ffffcc"), (10, 20, "10–20 %", "#c2e699"),
        (20, 30, "20–30 %", "#78c679"), (30, 100, "≥30 % (pass)", "#238443"),
    ])
    dwellings.append(canopy)

    # --- boundaries on top ---------------------------------------------------------------------
    districts = vec("districts", "Districts (OSM)")
    districts.setRenderer(QgsSingleSymbolRenderer(fill("#00000000", "#333333", 0.5)))
    muni = vec("municipality", "Municipality")
    muni.setRenderer(QgsSingleSymbolRenderer(fill("#00000000", "#111111", 0.9)))

    trees = vec("trees", "Trees (crown centroids)")
    tsym = QgsMarkerSymbol.createSimple({
        "name": "circle", "color": "#2f7d32", "size": "0.9", "outline_style": "no",
        "size_unit": "MM",
    })
    trees.setRenderer(__import__("qgis.core", fromlist=["QgsSingleSymbolRenderer"]).QgsSingleSymbolRenderer(tsym))
    trees.setOpacity(0.75)
    # 3D extrusion belongs on the coloured footprints; the plain buildings layer is 2D context only
    setup_3d(dwellings[0], trees)

    order = [water, woodland, green, paths, buildings, vis, trees, *dwellings, districts, muni]
    for lyr in order:
        project.addMapLayer(lyr, False)

    # terrain source for 3D: the absolute DSM. Hidden by default (it is a surface, not a paint layer)
    # so nothing is draped over the result; scripts/qgis_open_3d.py picks it up by name.
    terrain_path = RAS / "terrain_dsm.tif"
    terrain = None
    if terrain_path.exists():
        terrain = QgsRasterLayer(str(terrain_path), "DSM (3D terrain)", "gdal")
        if terrain.isValid():
            project.addMapLayer(terrain, False)
        else:
            print("WARN: terrain COG present but did not load")
            terrain = None

    root = project.layerTreeRoot()
    # first child in the tree is drawn LAST (on top), so the result group goes in first
    g_res = root.insertGroup(0, "Result — 3-30-300 (kies één laag per indicator)")
    g_trees = root.insertGroup(1, "Bomen en zichtbaarheid")
    g_adm = root.insertGroup(2, "Bestuurlijke grenzen")
    group_3d = root.insertGroup(3, "3D (real roofs)")
    if terrain is not None:
        group_3d.addLayer(terrain)
        group_3d.findLayer(terrain.id()).setItemVisibilityChecked(False)  # terrain source, invisible
    g_base = root.insertGroup(4, "Basemap")
    for lyr, grp in ((water, g_base), (woodland, g_base), (green, g_base), (paths, g_base),
                     (buildings, g_base), (vis, g_trees), (trees, g_trees),
                     (districts, g_adm), (muni, g_adm)):
        grp.addLayer(lyr)
    for lyr in dwellings:
        g_res.addLayer(lyr)
    # only the rule-3 styling visible at load, the rest toggled on demand
    for i, lyr in enumerate(dwellings):
        node = g_res.findLayer(lyr.id())
        node.setItemVisibilityChecked(i == 0)
    g_trees.findLayer(vis.id()).setItemVisibilityChecked(False)
    g_trees.findLayer(trees.id()).setItemVisibilityChecked(False)

    project.setTitle("Palma de Mallorca — 3-30-300 (PNOA LiDAR 2024)")

    # Default view: the municipality is a MultiPolygon including Cabrera, 60 km south of the city;
    # using its full bbox makes the map unreadable. Use the p10-p90 box of building centroids that
    # export_qgis.py computed, i.e. where the homes actually are.
    import json

    from qgis.core import QgsRectangle, QgsReferencedRectangle

    focus_file = BASE / "focus_bbox.json"
    view_extent = muni.extent()
    if focus_file.exists():
        f = json.loads(focus_file.read_text())
        rect = QgsRectangle(f["xmin"], f["ymin"], f["xmax"], f["ymax"])
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(rect, project.crs()))
        view_extent = rect
        print(f"default view: {rect.toString(1)}")

    if not project.write(str(PROJECT)):
        sys.exit("FATAL: project.write failed")

    # QgsProject.write() stores absolute datasources regardless of Paths/Absolute, so rewrite the
    # .qgs entry inside the .qgz. Relative paths make the folder portable (Mac -> Windows).
    import re
    import zipfile

    with zipfile.ZipFile(PROJECT) as z:
        name = [n for n in z.namelist() if n.endswith(".qgs")][0]
        xml = z.read(name).decode("utf-8")
    abs_base = str(BASE) + "/"
    xml = xml.replace(abs_base, "./")
    # 3D view: generated from Qgs3DMapSettings, injected into <qgis> so it opens with the project
    view_xml = build_3d_view_xml(
        project, terrain,
        [lyr for lyr in (dwellings[0], districts, muni, buildings) if lyr is not None],
        view_extent,
    )
    if view_xml and "</qgis>" in xml:
        xml = xml.replace("</qgis>", view_xml + "</qgis>", 1)
        print("3D view injected: 'Palma 3D'")
    with zipfile.ZipFile(PROJECT, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, xml)
    remaining = len(re.findall(rf"{re.escape(str(BASE))}", xml))
    rel_count = xml.count('datasource="./')
    total = xml.count("datasource=")
    print(f"relative datasources: {rel_count} of {total} (absolute left: {remaining})")

    print(f"written: {PROJECT} ({PROJECT.stat().st_size / 1e6:.1f} MB)")
    print(f"layers: {len(project.mapLayers())}")
    app.exitQgis()


if __name__ == "__main__":
    main()
