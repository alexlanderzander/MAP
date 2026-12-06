"""Build a QGIS project that shows every layer of berlin-daten.gpkg at once (run with QGIS' python-qgis.bat).

  python-qgis.bat make_qgis_project.py GPKG OUT.qgz

Areas at the bottom, then lines, then points, sectors (1 km grid with labels) on top. Points and fine lines only draw
when zoomed in (1:25,000 or closer) so the whole city stays fast. Every layer can be switched on/off in the
Layers panel; click a feature with "Identify" to see all its data (height, floors, depth, species ...).
"""

import sqlite3
import sys

from qgis.core import (QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsFillSymbol,
                       QgsLineSymbol, QgsMarkerSymbol, QgsPalLayerSettings, QgsProject, QgsRendererCategory,
                       QgsSingleSymbolRenderer,
                       QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtGui import QColor

COLORS = {
    "building_plot": "#c8a27a", "building_part": "#b08a64", "roof": "#a0522d", "water": "#4a90d9",
    "water_depth_area": "#1f5fa8", "water_depth_line": "#123f73", "water_bank": "#2b6cb0", "waterway_line": "#3b82c4",
    "carriageway": "#7a7a7a", "sidewalk": "#d0d0d0", "cycleway": "#d9534f", "tram_track_bed": "#8e6c8a",
    "street_tree": "#2e8b3a", "park_tree": "#3f9e4d", "land_use": "#b5d99c", "road_centerline": "#444444",
    "curb": "#555555", "district": "#000000", "building_age_block": "#e8c07a", "bridge_area": "#9b59b6",
    "tunnel_area": "#6c3483", "subway_line": "#1a5fb4", "sbahn_line": "#2a9d3a", "tram_line": "#c01c28",
    "rail_line": "#333333", "street_lamp": "#f5c211", "traffic_sign": "#e66100", "traffic_signals": "#e01b24",
}
LAND_USE = {"park": "#9fd28a", "forest": "#5f9e55", "built": "#e4d6c3", "traffic": "#c9c9c9", "water": "#9cc3e8",
            "farm": "#e9e2a0", "other": "#eeeeee"}
DETAIL_SCALE = 25000


def symbol(kind, color, layer):
    c = QColor(color)
    if kind == "POINT":
        return QgsMarkerSymbol.createSimple({"name": "circle", "color": c.name(), "size": "1.6", "outline_style": "no"})
    if kind == "MULTILINESTRING":
        return QgsLineSymbol.createSimple({"color": c.name(), "width": "0.4"})
    if layer == "district":
        return QgsFillSymbol.createSimple({"style": "no", "outline_color": "#000000", "outline_width": "0.8"})
    c.setAlpha(170)
    return QgsFillSymbol.createSimple({"color": f"{c.red()},{c.green()},{c.blue()},{c.alpha()}",
                                       "outline_color": QColor(color).darker(130).name(), "outline_width": "0.1"})


def main(gpkg, out):
    app = QgsApplication([], False)
    app.initQgis()
    proj = QgsProject.instance()
    proj.setCrs(QgsCoordinateReferenceSystem("EPSG:25833"))
    con = sqlite3.connect(gpkg)
    rows = con.execute("SELECT c.table_name, g.geometry_type_name, c.description FROM gpkg_contents c "
                       "JOIN gpkg_geometry_columns g USING (table_name)").fetchall()
    order = {"MULTIPOLYGON": 0, "MULTILINESTRING": 1, "POINT": 2}
    rows.sort(key=lambda r: (r[0] == "sectors", order[r[1]], -(r[0] in ("land_use", "district")), r[0]))
    root = proj.layerTreeRoot()
    groups = {k: root.insertGroup(0, name) for k, name in
              (("MULTIPOLYGON", "Flaechen"), ("MULTILINESTRING", "Linien"), ("POINT", "Punkte"))}
    sect_group = root.insertGroup(0, "Sektoren 1 km")
    hidden = {"building_age_block", "district", "raw"}
    for name, gtype, _ in rows:
        lyr = QgsVectorLayer(f"{gpkg}|layername={name}", name, "ogr")
        if not lyr.isValid():
            print("INVALID", name)
            continue
        if name == "sectors":
            sym = QgsFillSymbol.createSimple({"style": "no", "outline_color": "#ff00ff", "outline_width": "0.5"})
            lyr.setRenderer(QgsSingleSymbolRenderer(sym))
            pal = QgsPalLayerSettings()
            pal.fieldName = "sector"
            fmt = QgsTextFormat(); fmt.setSize(9); fmt.setColor(QColor("#ff00ff"))
            pal.setFormat(fmt)
            pal.scaleVisibility, pal.maximumScale, pal.minimumScale = True, 0, 60000
            lyr.setLabeling(QgsVectorLayerSimpleLabeling(pal)); lyr.setLabelsEnabled(True)
            proj.addMapLayer(lyr, False); sect_group.addLayer(lyr)
            continue
        color = COLORS.get(name, QColor.fromHsv(hash(name) % 360, 160, 200).name())
        if name == "land_use" and lyr.fields().indexOf("category") >= 0:
            cats = [QgsRendererCategory(k, symbol(gtype, v, name), k) for k, v in LAND_USE.items()]
            cats.append(QgsRendererCategory("", symbol(gtype, "#eeeeee", name), "sonstige"))
            lyr.setRenderer(QgsCategorizedSymbolRenderer("category", cats))
        else:
            lyr.renderer().setSymbol(symbol(gtype, color, name))
        if gtype == "POINT" or (gtype == "MULTILINESTRING" and name not in ("subway_line", "sbahn_line", "tram_line",
                                                                            "rail_line", "waterway_line")):
            lyr.setScaleBasedVisibility(True); lyr.setMinimumScale(DETAIL_SCALE); lyr.setMaximumScale(0)
        proj.addMapLayer(lyr, False)
        node = groups[gtype].insertLayer(0, lyr)
        if name in hidden:
            node.setItemVisibilityChecked(False)
    proj.write(out)
    print("written", out, len(proj.mapLayers()), "layers")
    app.exitQgis()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
