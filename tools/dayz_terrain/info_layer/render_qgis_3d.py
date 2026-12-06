"""Render views of a QGIS project in 3D without the GUI (run with QGIS' python-qgis.bat).

  python-qgis.bat render_qgis_3d.py PROJECT.qgz OUT_DIR name:E:N:distance:pitch:yaw [...] [--exag 1]

Uses the project terrain (elevation properties) and the visible layers; vector layers with a 3D renderer are drawn as
3D objects, everything else is draped on the terrain like in QGIS' 3D map view.
"""

import sys

from qgis.core import QgsApplication, QgsProject, QgsRectangle, QgsVector3D, QgsPointXY
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor
from qgis._3d import Qgs3DMapScene, Qgs3DMapSettings, Qgs3DUtils, QgsOffscreen3DEngine


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    exag = 1.0
    if "--exag" in sys.argv:
        exag = float(sys.argv[sys.argv.index("--exag") + 1]); args.remove(str(sys.argv[sys.argv.index("--exag") + 1]))
    project, out, views = args[0], args[1], args[2:]
    app = QgsApplication([], True); app.initQgis()
    p = QgsProject.instance(); p.read(project)
    s = Qgs3DMapSettings()
    s.setCrs(p.crs())
    s.setTransformContext(p.transformContext())
    s.setPathResolver(p.pathResolver())
    s.setMapThemeCollection(p.mapThemeCollection())
    tree = p.layerTreeRoot()
    layers = [n.layer() for n in tree.findLayers() if n.isVisible() and n.layer() is not None]
    s.setLayers(layers)
    s.configureTerrainFromProject(p.elevationProperties(), p.viewSettings().defaultViewExtent())
    s.setTerrainVerticalScale(exag)
    s.setBackgroundColor(QColor(200, 215, 230))
    s.setOutputDpi(96)
    ext = p.viewSettings().defaultViewExtent()
    s.setExtent(QgsRectangle(ext))
    s.setOrigin(QgsVector3D(ext.center().x(), ext.center().y(), 0))
    eng = QgsOffscreen3DEngine()
    eng.setSize(QSize(1800, 1100))
    scene = Qgs3DMapScene(s, eng)
    eng.setRootEntity(scene)
    for v in views:
        name, e, n, dist, pitch, yaw = v.split(":")
        cam = scene.cameraController()
        centre = s.mapToWorldCoordinates(QgsVector3D(float(e), float(n), 35.0))
        cam.setLookingAtPoint(centre, float(dist), float(pitch), float(yaw))
        img = Qgs3DUtils.captureSceneImage(eng, scene)
        img.save(f"{out}/{name}.png")
        print("written", name, flush=True)
    app.exitQgis()


if __name__ == "__main__":
    main()
