"""QGIS project for the 3D view of a pilot area (run with QGIS' python-qgis.bat).

  python-qgis.bat make_qgis_3d.py BASE.qgz PILOT_DIR OUT.qgz W S E N

BASE.qgz is the 2D project from make_qgis_project.py. Every data layer is limited to the pilot box (spatial index), the
game terrain (PILOT_DIR/gelaende.asc) becomes the project terrain, and the ground-contact patches
(PILOT_DIR/kontaktflaechen.geojson) are added as 3D polygons in their real size and colour. Open the project and use
View > 3D Map Views > New 3D Map View: the 2D map lies on the terrain, the patches sit on top.
"""

import sys

from qgis.core import (QgsApplication, QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsProject, QgsRasterDemTerrainProvider,
                       QgsRasterLayer, QgsRectangle, QgsRendererCategory, QgsVectorLayer, QgsReferencedRectangle,
                       QgsHillshadeRenderer)
from qgis.PyQt.QtGui import QColor
from qgis._3d import (QgsPhongMaterialSettings, QgsPolygon3DSymbol, QgsRuleBased3DRenderer)
from qgis.core import Qgis


def main(base, pilot, out, W, S, E, N):
    app = QgsApplication([], False); app.initQgis()
    p = QgsProject.instance(); p.read(base)
    m = 300.0
    sx = range(int((W - m - 368000) // 1000), int((E + m - 368000) // 1000) + 1)
    sz = range(int((S - m - 5796000) // 1000), int((N + m - 5796000) // 1000) + 1)
    sectors = '"sector" IN (' + ','.join(f"'{x:03d}_{z:03d}'" for x in sx for z in sz) + ')'
    for lyr in list(p.mapLayers().values()):
        if not isinstance(lyr, QgsVectorLayer):
            continue
        src = lyr.source()
        if "layername=" not in src:
            continue
        name = src.split("layername=")[1].split("|")[0]
        lyr.setDataSource(f"{pilot}/pilot-daten.gpkg|layername={name}", lyr.name(), "ogr")
        lyr.setScaleBasedVisibility(False)

    dem = QgsRasterLayer(f"{pilot}/gelaende.asc", "Gelaende (Spiel-Hoehen)")
    dem.setRenderer(QgsHillshadeRenderer(dem.dataProvider(), 1, 315, 45))
    p.addMapLayer(dem, False)
    p.layerTreeRoot().addLayer(dem)                      # bottom of the legend
    terrain = QgsRasterDemTerrainProvider(); terrain.setLayer(dem)
    p.elevationProperties().setTerrainProvider(terrain)

    patches = QgsVectorLayer(f"{pilot}/kontaktflaechen.geojson", "Kontaktflaechen (echte Groesse)", "ogr")
    cats, rules = [], QgsRuleBased3DRenderer.Rule(None)
    seen = {}
    for f in patches.getFeatures():
        seen.setdefault(f["layer"], f["colour"])
    for layer, colour in sorted(seen.items()):
        sym = QgsFillSymbol.createSimple({"color": colour, "outline_color": "0,0,0", "outline_width": "0.05",
                                          "outline_width_unit": "MapUnit"})
        cats.append(QgsRendererCategory(layer, sym, layer))
        s3 = QgsPolygon3DSymbol()
        s3.setAltitudeClamping(Qgis.AltitudeClamping.Terrain)
        s3.setOffset(0.15)
        s3.setExtrusionHeight(0.0)
        mat = QgsPhongMaterialSettings()
        mat.setDiffuse(QColor(colour)); mat.setAmbient(QColor(colour))
        s3.setMaterialSettings(mat)
        rule = QgsRuleBased3DRenderer.Rule(s3, f"\"layer\" = '{layer}'", layer)
        rules.appendChild(rule)
    patches.setRenderer(QgsCategorizedSymbolRenderer("layer", cats))
    patches.setRenderer3D(QgsRuleBased3DRenderer(rules))
    p.addMapLayer(patches, False)
    p.layerTreeRoot().insertLayer(0, patches)

    rect = QgsReferencedRectangle(QgsRectangle(W, S, E, N), p.crs())
    p.viewSettings().setDefaultViewExtent(rect)
    p.write(out)
    print("written", out, len(seen), "patch classes", patches.featureCount(), "patches")
    app.exitQgis()


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], a[2], *map(float, a[3:7]))
