"""Render one layer tile from the QGIS project as the ground colour of a validation build
(run with QGIS' python-qgis.bat). The game then shows the same map as QGIS, on the 3D terrain.

  python-qgis.bat render_qgis_tile.py PROJECT.qgz COL ROW OUT.png [--px 4096] [--mpp-symbol 1.0]

Tile box from the uvTransform of the layer materials: x0 = -192 + col*5760, z1 = 49344 - row*5760, size 6144 m.
Symbol sizes are scaled so that 1 mm on the map = MPP_SYMBOL metres on the ground (lamps ~1.6 m, lines ~0.4 m).
Scale-based visibility is switched off so every layer is drawn.
"""

import argparse

from qgis.core import QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRectangle
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor

ORIGIN = (368000.0, 5796000.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project"); ap.add_argument("col", type=int); ap.add_argument("row", type=int); ap.add_argument("out")
    ap.add_argument("--px", type=int, default=4096); ap.add_argument("--mpp-symbol", type=float, default=1.0)
    a = ap.parse_args()
    app = QgsApplication([], False); app.initQgis()
    p = QgsProject.instance(); p.read(a.project)
    x0 = -192.0 + a.col * 5760.0
    z1 = 49344.0 - a.row * 5760.0
    rect = QgsRectangle(x0 + ORIGIN[0], z1 - 6144.0 + ORIGIN[1], x0 + 6144.0 + ORIGIN[0], z1 + ORIGIN[1])
    layers = []
    for node in p.layerTreeRoot().findLayers():
        lyr = node.layer()
        if lyr.name() in ("sectors", "district", "building_age_block"):
            continue
        if node.isVisible() or lyr.name() not in ("raw",):
            lyr.setScaleBasedVisibility(False)
            layers.append(lyr)
    s = QgsMapSettings()
    s.setLayers(layers); s.setDestinationCrs(p.crs()); s.setExtent(rect)
    s.setOutputSize(QSize(a.px, a.px)); s.setBackgroundColor(QColor("#f2efe9"))
    mpp = 6144.0 / a.px
    s.setOutputDpi(25.4 * a.mpp_symbol / mpp)          # 1 mm = mpp_symbol metres
    j = QgsMapRendererParallelJob(s); j.start(); j.waitForFinished()
    j.renderedImage().save(a.out)
    print("written", a.out, len(layers), "layers")
    app.exitQgis()


if __name__ == "__main__":
    main()
