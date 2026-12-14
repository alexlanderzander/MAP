"""Acceptance checks that distinguish DayZ geometry from a facade photograph."""
import json
import os
from pathlib import Path
import unittest

import trimesh
import dayz_arch_model as arch

ROOT = Path(__file__).resolve().parents[2]
PILOT = Path(os.environ.get("FRONTAGE_TEST_PILOT", str(ROOT / "facade_rebuild" / "pilot")))
OUT = Path(os.environ.get("FRONTAGE_TEST_OUTPUT", str(ROOT / "facade_rebuild" / "new_model")))


def face_components(mesh):
    """Split welded source faces by shared edges without optional graph engines.

    Keep original winding and do not fill holes or repair invalid components.
    """
    neighbors=[[] for _ in mesh.faces]
    for a,b in mesh.face_adjacency:
        neighbors[a].append(b)
        neighbors[b].append(a)
    unseen=set(range(len(mesh.faces)))
    while unseen:
        start=min(unseen)
        unseen.remove(start)
        stack=[start]; indices=[]
        while stack:
            face=stack.pop(); indices.append(face)
            for other in neighbors[face]:
                if other in unseen:
                    unseen.remove(other); stack.append(other)
        part=trimesh.Trimesh(vertices=mesh.vertices.copy(),
                             faces=mesh.faces[sorted(indices)],process=False)
        part.remove_unreferenced_vertices()
        yield part


class RoofMaterialTests(unittest.TestCase):
    def test_roof_uv_uses_true_surface_metres_and_is_winding_independent(self):
        import numpy as np
        points=[(0.,0.,0.),(2.,0.,0.),(2.,4.,3.),(0.,4.,3.)]
        expected={(0.,0.,0.):(0.,0.),(2.,0.,0.):(1.,0.),
                  (2.,4.,3.):(1.,2.5),(0.,4.,3.):(0.,2.5)}
        for faces in (((0,1,2),(0,2,3)),((2,1,0),(3,2,0))):
            maker=arch.MeshMaker(None,None)
            for face in faces:
                maker.tri(*(points[i] for i in face),"roof_original","roof")
            rec=maker.groups[("roof_original","roof")]
            for p,uv in zip(rec["vertices"],rec["uv"]):
                np.testing.assert_allclose(uv,expected[tuple(p)],atol=1e-8,rtol=0)

    def test_finish_uv_preserves_metric_scale_on_rotated_wall_and_trim(self):
        import numpy as np
        for points, expected in (
            ([(0.,0.,0.),(3.,4.,0.),(3.,4.,2.),(0.,0.,2.)],
             [(0.,0.),(2.5,0.),(2.5,1.),(0.,1.)]),
            ([(0.,0.,0.),(2.,0.,0.),(2.,4.,3.),(0.,4.,3.)],
             [(0.,0.),(1.,0.),(1.,2.5),(0.,2.5)]),
        ):
            for faces in (((0,1,2),(0,2,3)),((2,1,0),(3,2,0))):
                maker=arch.MeshMaker(None,None)
                for face in faces:
                    maker.tri(*(points[i] for i in face),"trim","stone")
                rec=maker.groups[("trim","stone")]
                for p,uv in zip(rec["vertices"],rec["uv"]):
                    np.testing.assert_allclose(uv,expected[points.index(tuple(p))],atol=1e-8,rtol=0)

    def test_transom_grain_follows_horizontal_length_on_rotated_walls(self):
        import numpy as np
        points=[(0.,0.,0.),(3.,4.,0.),(3.,4.,2.),(0.,0.,2.)]
        expected=[(0.,0.),(0.,2.5),(-1.,2.5),(-1.,0.)]
        for kind in ("transom","shop_transom","window_sash_rail","courtyard_sash_rail"):
            for faces in (((0,1,2),(0,2,3)),((2,1,0),(3,2,0))):
                maker=arch.MeshMaker(None,None)
                for face in faces:
                    maker.tri(*(points[i] for i in face),kind,"wood")
                rec=maker.groups[(kind,"wood")]
                for p,uv in zip(rec["vertices"],rec["uv"]):
                    np.testing.assert_allclose(uv,expected[points.index(tuple(p))],atol=1e-8,rtol=0)
        # Unrotated caps, vertical mullions and nonwood material stay identical.
        for kind,mat,pts in (("transom","wood",[(0.,0.,0.),(3.,4.,0.),(1.,4.,0.)]),
                             ("mullion","wood",points[:3]),("window_sash","wood",points[:3]),
                             ("courtyard_sash","wood",points[:3]),("transom","stone",points[:3])):
            maker=arch.MeshMaker(None,None)
            maker.tri(*pts,kind,mat)
            maker.tri(*pts,"control",mat)
            np.testing.assert_allclose(maker.groups[(kind,mat)]["uv"],maker.groups[("control",mat)]["uv"])

    def test_finish_uv_frame_is_computed_once_per_triangle(self):
        import numpy as np
        from unittest.mock import patch
        maker=arch.MeshMaker(None,None)
        points=[(0.,0.,0.),(3.,4.,0.),(3.,4.,2.)]
        with patch.object(arch.np,"cross",wraps=np.cross) as cross:
            maker.tri(*points,"trim","stone")
        # One cross for the face normal and one for the UV frame.
        self.assertEqual(cross.call_count,2)
        np.testing.assert_allclose(maker.groups[("trim","stone")]["uv"],
                                   [(0.,0.),(2.5,0.),(2.5,1.)],atol=1e-8,rtol=0)

    def test_finish_uv_near_diagonal_shared_edge_is_not_mirrored(self):
        import numpy as np
        p=np.array([4.,2.,0.]); q=p+[0.,0.,2.]
        maker=arch.MeshMaker(None,None)
        maker.tri(p,q,p+[1.,-1.000001,0.],"trim","stone")
        maker.tri(q,p,p+[-1.,.999999,0.],"trim","stone")
        uv=maker.groups[("trim","stone")]["uv"]
        np.testing.assert_allclose(uv[0],uv[4],atol=1e-5,rtol=0)
        np.testing.assert_allclose(uv[1],uv[3],atol=1e-5,rtol=0)

    def test_roof_seams_tile_in_both_axes(self):
        import numpy as np
        from weathered_materials import roof_seam_distance
        u = np.linspace(.005, .995, 100)[None, :]
        v = np.linspace(.015, .985, 97)[:, None]
        reference = roof_seam_distance(u, v)
        for du, dv in ((1, 0), (0, 1), (-1, -1)):
            np.testing.assert_allclose(roof_seam_distance(u+du, v+dv), reference, atol=1e-12, rtol=0)

    def test_stagger_continues_across_tile_edge(self):
        import numpy as np
        from weathered_materials import roof_seam_distance
        x = np.array([0., .05])
        for row in range(-1, 11):
            v = (row+.5)/10
            expected = [0., .1] if row % 2 == 0 else [.1, 0.]
            np.testing.assert_allclose(roof_seam_distance(x, v), expected, atol=1e-12, rtol=0)


class PackedSourceReceiptTests(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        import reference_quality as quality
        self.quality = quality
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.addon = root / "addon"
        tile = self.addon / "lod2_391_5820"
        tile.mkdir(parents=True)
        self.animated = tile / "house.p3d"
        self.pbo = root / "house.pbo"
        self.animated.write_bytes(b"MLOD fixture")
        self.pbo.write_bytes(b"source fixture")
        assets = {}
        for suffix, count in (("paa", 27), ("rvmat", 9)):
            for i in range(count):
                path = tile / f"material_{i}.{suffix}"
                path.write_bytes(path.name.encode("ascii"))
                assets[f"{tile.name}\\{path.name}"] = quality.sha(path)
        # RVMAT bytes change on rapification; PAA bytes do not.
        packed = {key: ("a" * 64 if key.endswith(".rvmat") else value)
                  for key, value in assets.items()}
        self.report = {"model_sha256": quality.sha(self.animated),
                       "pbo_sha256": quality.sha(self.pbo),
                       "source_asset_sha256": assets,
                       "packed_asset_sha256": packed}

    def checks(self):
        return self.quality.packed_source_checks(
            self.addon, self.animated, self.pbo, self.report)

    def test_visual_preview_receipt_rejects_missing_or_mutated_glb(self):
        import struct
        path = self.pbo.parent / "preview.glb"
        # Minimal GLB 2.0 with a padded JSON chunk.
        body = struct.pack("<I4s", 4, b"JSON") + b"{}  "
        original = struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body
        path.write_bytes(original)
        validation = {"glb_sha256": self.quality.sha(path)}
        check = self.quality.visual_preview_check
        self.assertTrue(check(path, validation))
        self.assertFalse(check(path, {}))
        for changed in (original[:-1] + b"X", original[:-1], b"bad!" + original[4:],
                        original[:4] + struct.pack("<I", 1) + original[8:]):
            with self.subTest(data=changed):
                path.write_bytes(changed)
                self.assertFalse(check(path, validation))
                if changed != original[:-1] + b"X":
                    self.assertFalse(check(path, {"glb_sha256": self.quality.sha(path)}))
        path.unlink()
        self.assertFalse(check(path, validation))

    def test_exact_receipt_and_same_size_model_or_pbo_tampering(self):
        self.assertTrue(all(self.checks().values()))
        for path, key in ((self.animated, "packed_model_hash"),
                          (self.pbo, "packed_pbo_hash")):
            with self.subTest(key=key):
                original = path.read_bytes()
                path.write_bytes(b"x" + original[1:])
                self.assertEqual(len(path.read_bytes()), len(original))
                self.assertFalse(self.checks()[key])
                path.write_bytes(original)
        self.assertTrue(all(self.checks().values()))

    def test_material_receipt_rejects_replaced_missing_or_extra_assets(self):
        path = self.animated.parent / "material_0.paa"
        original = path.read_bytes()
        path.write_bytes(b"x" + original[1:])
        self.assertFalse(self.checks()["packed_material_hashes"])
        path.write_bytes(original)
        path.unlink()
        self.assertFalse(self.checks()["packed_material_hashes"])
        path.write_bytes(original)
        extra = self.animated.parent / "unexpected.rvmat"
        extra.write_bytes(b"extra")
        self.assertFalse(self.checks()["packed_material_hashes"])
        extra.unlink()
        self.assertTrue(all(self.checks().values()))
        key = "lod2_391_5820\\material_0.paa"
        self.report["packed_asset_sha256"][key] = "0" * 64
        self.assertFalse(self.checks()["packed_material_hashes"])
        self.report["packed_asset_sha256"][key] = self.report["source_asset_sha256"][key]
        self.assertTrue(all(self.checks().values()))
        self.report["packed_asset_sha256"].pop(key)
        self.assertFalse(self.checks()["packed_material_hashes"])


    def test_config_receipt_rejects_missing_changed_or_unbound_config(self):
        import copy
        vehicle = self.addon / "config.cpp"
        skeleton = self.animated.parent / "model.cfg"
        vehicle.write_bytes(b"vehicle config")
        skeleton.write_bytes(b"skeleton config")
        key = self.animated.parent.name + "\\model.cfg"
        vh, sh = self.quality.sha(vehicle), self.quality.sha(skeleton)
        report = {"source_config_sha256": {"config.cpp": vh, key: sh},
                  "packed_config_sha256": {"config.bin": "a" * 64, key: sh}}
        door = {"vehicle_config_sha256": vh, "model_config_sha256": sh}

        def check(r=report, d=door):
            return self.quality.packed_config_checks(self.addon, self.animated, r, d)

        self.assertTrue(check())
        for path in (vehicle, skeleton):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(b"X" + original[1:])
                self.assertFalse(check())
                path.unlink()
                self.assertFalse(check())
                path.write_bytes(original)
        for mapkey in ("source_config_sha256", "packed_config_sha256"):
            for name in report[mapkey]:
                with self.subTest(mapkey=mapkey, missing=name):
                    bad = copy.deepcopy(report)
                    bad[mapkey].pop(name)
                    self.assertFalse(check(bad))
            bad = copy.deepcopy(report)
            bad[mapkey]["extra.cfg"] = "0" * 64
            self.assertFalse(check(bad))
        for name in door:
            bad = dict(door)
            bad[name] = "0" * 64
            self.assertFalse(check(d=bad))
        bad = copy.deepcopy(report)
        bad["packed_config_sha256"]["config.bin"] = "invalid"
        self.assertFalse(check(bad))
        bad = copy.deepcopy(report)
        bad["packed_config_sha256"][key] = "0" * 64
        self.assertFalse(check(bad))
        self.assertTrue(check())


class PedimentMeshTests(unittest.TestCase):
    def test_face_component_audit_rejects_inverted_and_open_mesh(self):
        boxes=[]
        for i in range(6):
            beam=trimesh.creation.box(extents=[1,.275,.11])
            beam.apply_translation([i*2,0,0])
            boxes.append(beam)
        mesh=trimesh.util.concatenate(boxes)
        parts=list(face_components(mesh))
        self.assertEqual(len(parts),6)
        self.assertTrue(all(p.is_volume and len(p.faces)==12 for p in parts))
        boxes[2].invert()
        damaged=trimesh.util.concatenate(boxes)
        self.assertEqual(sum(not p.is_volume for p in face_components(damaged)),1)
        mesh.update_faces(list(range(1,len(mesh.faces))))
        self.assertFalse(mesh.is_watertight)
        self.assertTrue(any(not p.is_volume for p in face_components(mesh)))

    def test_sloped_pediment_beam_is_closed_and_outward(self):
        import numpy as np
        # Survey-aligned straight edge, both ascending and descending
        # beams, and both endpoint orders.
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        for endpoints in ((1.,2.,2.,2.5),(2.,2.5,3.,2.),(2.,2.5,1.,2.)):
            with self.subTest(endpoints=endpoints):
                maker=arch.MeshMaker(facade,None)
                maker.beam2(*endpoints,"pediment_test","stone")
                raw=maker.groups[("pediment_test","stone")]
                mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
                self.assertEqual(len(mesh.faces),12)
                self.assertTrue(mesh.is_watertight)
                self.assertTrue(mesh.is_winding_consistent)
                self.assertTrue(mesh.is_volume)
                u0,z0,u1,z1=endpoints
                self.assertAlmostEqual(mesh.volume,np.hypot(u1-u0,z1-z0)*.11*.275,places=7)
                centers=mesh.triangles_center
                exposed=mesh.face_normals[np.isclose(centers[:,1],.22)]
                recessed=mesh.face_normals[np.isclose(centers[:,1],-.055)]
                self.assertEqual(len(exposed),2)
                self.assertEqual(len(recessed),2)
                self.assertTrue(np.all(exposed[:,1]>.999))
                self.assertTrue(np.all(recessed[:,1]<-.999))


    def test_pediment_apex_mitre_closes_notch_without_overlap(self):
        import math
        import numpy as np
        from shapely.geometry import MultiPoint
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        maker=arch.MeshMaker(facade,None)
        maker.beam2(1.,2.,2.,2.5,"left","stone",mitre_end=True)
        maker.beam2(2.,2.5,3.,2.,"right","stone",mitre_start=True)
        corners=[]
        polygons=[]
        for kind in ("left","right"):
            raw=maker.groups[(kind,"stone")]
            mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
            self.assertEqual(len(mesh.faces),12)
            self.assertTrue(mesh.is_volume)
            self.assertAlmostEqual(mesh.volume,math.hypot(1.,.5)*.11*.275,places=7)
            seam=mesh.vertices[np.isclose(mesh.vertices[:,0],2.)]
            self.assertEqual(len(seam),4)
            corners.append(sorted(map(tuple,seam)))
            polygons.append(MultiPoint(mesh.vertices[:,[0,2]]).convex_hull)
        np.testing.assert_allclose(corners[0],corners[1],atol=1e-8,rtol=0)
        self.assertAlmostEqual(polygons[0].intersection(polygons[1]).area,0.,places=10)
        self.assertAlmostEqual(polygons[0].intersection(polygons[1]).length,.11*math.hypot(1.,.5),places=7)

class DownpipeMeshTests(unittest.TestCase):
    def test_round_pipe_is_closed_outward_and_fits_survey(self):
        import math
        import numpy as np
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[3.,4.]]))
        for u in (.57,facade.length-.48):
            maker=arch.MeshMaker(facade,None)
            maker.downpipe(u,.215,.48,14.28)
            raw=maker.groups[("rainwater_pipe","metal")]
            mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
            self.assertEqual(len(mesh.faces),44)
            self.assertTrue(mesh.is_watertight)
            self.assertTrue(mesh.is_winding_consistent)
            self.assertTrue(mesh.is_volume)
            self.assertAlmostEqual(mesh.volume,6*.046**2*math.sin(math.pi/6)*13.8,places=7)
            center=facade.point(u,.215,0,facade.segment(u))[:2]
            np.testing.assert_allclose(np.linalg.norm(mesh.vertices[:,:2]-center,axis=1),
                                       .046,atol=1e-8,rtol=0)
            self.assertEqual(len(maker.collision),0)
        with self.assertRaises(ValueError):
            maker.downpipe(.01,.215,.48,14.28)


class CorniceMeshTests(unittest.TestCase):
    def test_second_storey_hood_is_molded_closed_and_visual_only(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        for points in ([origin,origin+[5.,0.]],
                       [origin,origin+[2.,0.],origin+[5.,.3]]):
            facade=arch.GeoFacade(np.array(points))
            maker=arch.MeshMaker(facade,None)
            op={"u0":1.4,"u1":2.57,"z0":8.03,"z1":10.36,"storey":2}
            maker.create_window(op)
            raw=maker.groups[("lintel_cap","stone")]
            mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
            self.assertTrue(mesh.is_volume)
            self.assertGreater(len(mesh.faces),12)
            np.testing.assert_allclose(mesh.bounds[:,2],[10.46,10.57],atol=1e-8)
            # Sample the middle of the first segment, away from the mitre.
            self.assertTrue(any(abs(p[1]-.18)<1e-7 for p in mesh.vertices))
            self.assertTrue(any(abs(p[1]-.045)<1e-7 for p in mesh.vertices))
            self.assertFalse(maker.collision)


    def test_concave_cornices_have_exact_caps_and_outward_winding(self):
        import numpy as np
        from shapely.geometry import Polygon
        from shapely import union_all
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        for projection in (.14,.18,.25,.31,.42):
            profile=[(-.07,-.18),(.01,-.18),(.01,-.10),(projection,-.05),
                     (projection,.09),(.03,.17),(-.07,.17)]
            expected=Polygon(profile)
            for coords in (profile,profile[::-1]):
                with self.subTest(projection=projection, reversed=coords!=profile):
                    maker=arch.MeshMaker(facade,None)
                    maker.profile(0.,4.,coords,"cornice_test","stone")
                    raw=maker.groups[("cornice_test","stone")]
                    mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
                    self.assertTrue(mesh.is_volume)
                    self.assertEqual(len(mesh.faces),24)
                    self.assertAlmostEqual(mesh.volume,4.*expected.area,places=7)
                    for x,sign in ((0.,-1),(4.,1)):
                        caps=mesh.triangles[np.isclose(mesh.triangles_center[:,0],x)]
                        self.assertEqual(len(caps),5)
                        polygons=[Polygon(t[:,1:]) for t in caps]
                        self.assertAlmostEqual(sum(p.area for p in polygons),expected.area,places=9)
                        self.assertLess(union_all(polygons).symmetric_difference(expected).area,1e-9)
                        normals=mesh.face_normals[np.isclose(mesh.triangles_center[:,0],x)]
                        self.assertTrue(np.all(normals[:,0]*sign>.999))

    def test_bent_cornice_mitre_is_closed_without_internal_caps(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        profile=[(-.07,-.18),(.01,-.18),(.01,-.10),(.42,-.05),
                 (.42,.09),(.03,.17),(-.07,.17)]
        for sign in (-1,1):
            with self.subTest(bend=sign):
                facade=arch.GeoFacade(np.array([origin,origin+[3.,0.],
                                                origin+[6.,sign*1.]]))
                maker=arch.MeshMaker(facade,None)
                maker.profile(0.,facade.length,profile,"cornice_test","stone")
                raw=maker.groups[("cornice_test","stone")]
                mesh=trimesh.Trimesh(vertices=raw["vertices"],faces=raw["faces"],process=True)
                self.assertTrue(mesh.is_volume)
                self.assertEqual(len(mesh.faces),38)
                n0,n1=facade.outward
                mitre=(n0+n1)/(1.+np.dot(n0,n1))
                for d,z in profile:
                    point=np.array([*(np.array([3.,0.])+d*mitre),z])
                    self.assertEqual(np.count_nonzero(np.linalg.norm(mesh.vertices-point,axis=1)<1e-7),1)
                    self.assertAlmostEqual(np.dot(point[:2]-[3.,0.],n0),d,places=8)
                    self.assertAlmostEqual(np.dot(point[:2]-[3.,0.],n1),d,places=8)

    def test_trim_sections_cross_survey_vertex_as_one_closed_volume(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        for bend in (0.,-.5,.5):
            facade=arch.GeoFacade(np.array([origin,origin+[3.,0.],
                                            origin+[6.,bend]]))
            for kind,mat in (("shop_plinth","stone"),("shop_transom","wood"),
                             ("shop_mullion","wood"),("sill","stone"),
                             ("window_casing","trim"),("pediment_base","stone"),
                             ("portal_head","trim"),("threshold","stone"),
                             ("shop_head","trim"),("shop_sign_band","trim"),
                             ("shop_glazing","glass")):
                with self.subTest(bend=bend,kind=kind):
                    maker=arch.MeshMaker(facade,None)
                    maker.prism(2.4,3.6,-.2,.12,1.,1.3,kind,mat)
                    raw=maker.groups[(kind,mat)]
                    mesh=trimesh.Trimesh(vertices=raw["vertices"],
                                         faces=raw["faces"],process=True)
                    self.assertTrue(mesh.is_volume)
                    self.assertEqual(len(mesh.faces),20)
                    self.assertFalse(maker.collision)
                    self.assertEqual(len({tuple(sorted(f)) for f in mesh.faces}),20)
                    n0,n1=facade.outward
                    offset=(n0+n1)/(1.+np.dot(n0,n1))
                    for d in (-.2,.12):
                        for z in (1.,1.3):
                            p=np.array([*(np.array([3.,0.])+offset*d),z])
                            self.assertEqual(np.count_nonzero(
                                np.linalg.norm(mesh.vertices-p,axis=1)<1e-7),1)

    def test_invalid_profile_is_rejected(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        maker=arch.MeshMaker(facade,None)
        with self.assertRaises(ValueError):
            maker.profile(0,4,[(0,0),(1,1),(1,0),(0,1)],"cornice_test","stone")
        self.assertFalse(maker.groups)


class MasonryBoundaryTests(unittest.TestCase):
    def test_exact_internal_seams_removed_without_changing_shell_or_collision(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        maker=arch.MeshMaker(facade,None)
        maker.process_openings([])
        self.assertEqual(len(maker.collision),3)
        self.assertEqual(maker.proofs["internal_masonry_triangles_removed"],8)
        self.assertAlmostEqual(maker.proofs["front_wall_area_m2"],5*arch.STREET_EAVE)
        mesh=trimesh.util.concatenate([
            trimesh.Trimesh(vertices=g["vertices"],faces=g["faces"],process=False)
            for g in maker.groups.values()])
        mesh.merge_vertices()
        self.assertEqual(len(mesh.faces),28)
        self.assertTrue(mesh.is_volume)
        self.assertAlmostEqual(mesh.volume,5*arch.THICKNESS*arch.STREET_EAVE,places=7)
        self.assertAlmostEqual(mesh.area,2*(5*arch.THICKNESS+5*arch.STREET_EAVE+
                                           arch.THICKNESS*arch.STREET_EAVE),places=7)

    def test_window_seams_trim_only_hidden_edge_intervals(self):
        import numpy as np
        from shapely.geometry import box
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        maker=arch.MeshMaker(facade,None)
        opening={"u0":1.,"u1":4.,"z0":5.,"z1":6.}
        maker.process_openings([opening])
        solid=box(0,0,5,arch.STREET_EAVE).difference(box(1,5,4,6))
        expected=2*solid.area+arch.THICKNESS*solid.length
        mesh=trimesh.util.concatenate([
            trimesh.Trimesh(vertices=g["vertices"],faces=g["faces"],process=False)
            for g in maker.groups.values()])
        self.assertAlmostEqual(mesh.area,expected,places=7)
        self.assertGreater(maker.proofs["partial_masonry_triangles_removed"],0)
        self.assertAlmostEqual(maker.proofs["front_wall_area_m2"],solid.area,places=7)
        # Collision solids retain the exact full wall minus the window.
        self.assertAlmostEqual(sum(
            abs(np.cross(np.subtract(c["plan"][1],c["plan"][0]),
                         np.subtract(c["plan"][3],c["plan"][0]))) *
            (c["limits"][1]-c["limits"][0]) for c in maker.collision),
            solid.area*arch.THICKNESS,places=7)

    def test_fractional_survey_corners_do_not_create_sliver_colliders(self):
        import numpy as np
        from shapely.geometry import Polygon
        origin=arch.ORIGIN[:2]
        for corner in (5.123456,5.123454):
            with self.subTest(corner=corner):
                facade=arch.GeoFacade(np.array([origin,origin+[corner,0.],
                                                origin+[corner+3.654324,1.123457]]))
                maker=arch.MeshMaker(facade,None)
                maker.process_openings([])
                # Three material bands per straight segment, no extra
                # convex components from rounding past the corner.
                self.assertEqual(len(maker.collision),6)
                areas=[Polygon(c["plan"]).area for c in maker.collision]
                self.assertGreater(min(areas),.1)
                self.assertAlmostEqual(maker.proofs["front_wall_area_m2"],
                                       facade.length*arch.STREET_EAVE,places=10)
                self.assertAlmostEqual(sum(a*(c["limits"][1]-c["limits"][0])
                                           for a,c in zip(areas,maker.collision)),
                                       facade.length*arch.STREET_EAVE*arch.THICKNESS,delta=1e-7)

    def test_aperture_crossing_fractional_corner_preserves_exact_wall_area(self):
        import numpy as np
        from shapely.geometry import Polygon
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.123456,0.],
                                        origin+[8.777780,1.123457]]))
        maker=arch.MeshMaker(facade,None)
        opening={"u0":4.111113,"u1":6.222227,"z0":5.,"z1":6.}
        maker.process_openings([opening])
        area=facade.length*arch.STREET_EAVE-(opening["u1"]-opening["u0"])
        self.assertAlmostEqual(maker.proofs["front_wall_area_m2"],area,places=10)
        areas=[Polygon(c["plan"]).area for c in maker.collision]
        self.assertGreater(min(areas),.1)
        self.assertAlmostEqual(sum(a*(c["limits"][1]-c["limits"][0])
                                   for a,c in zip(areas,maker.collision)),
                               area*arch.THICKNESS,delta=1e-7)

    def test_partial_seam_never_increases_face_count(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        maker=arch.MeshMaker(facade,None)
        plane=(0,"z",2.,-.27,0.)
        # A small middle contact splits one large quad into two, while
        # removing the opposing quad. Exactly the same face budget.
        edges=[(plane,1,0.,5.,"masonry","trim"),
               (plane,-1,2.,3.,"masonry_return","plaster")]
        faces=[]
        maker.emit_exposed_masonry_edges(edges,faces)
        self.assertEqual(len(faces),2)
        for quad,kind,mat in faces:
            x=[p[0] for p in quad]
            self.assertTrue(max(x)<=2. or min(x)>=3.)
            self.assertEqual(mat,"trim")
        self.assertEqual(maker.proofs["partial_masonry_triangles_removed"],0)

    def test_partial_or_ambiguous_faces_are_not_removed(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        facade=arch.GeoFacade(np.array([origin,origin+[5.,0.]]))
        q=[(0,0,0),(1,0,0),(1,1,0),(0,1,0)]
        p=[(x*.5,y,z) for x,y,z in q]
        for faces in ([q,p[::-1]],[q,q],[q,q[::-1],q]):
            with self.subTest(faces=faces):
                maker=arch.MeshMaker(facade,None)
                maker.emit_masonry_boundary([(f,"masonry","stone") for f in faces])
                self.assertEqual(maker.proofs["internal_masonry_triangles_removed"],0)
                self.assertEqual(len(maker.groups[("masonry","stone")]["faces"]),2*len(faces))


class WindowGlazingTests(unittest.TestCase):
    def test_recessed_panes_seat_in_all_four_sash_edges(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        # All three street window dimensions and both orthogonal/oblique
        # survey frames. Inspect the emitted geometry, not constructor inputs.
        for direction in ((1.,0.),(.6,.8)):
            facade=arch.GeoFacade(np.array([origin,origin+10*np.array(direction)]))
            for op in arch.aperture_schedule():
                if op["kind"]!="window" or op["bay"]!=0:
                    continue
                with self.subTest(direction=direction,storey=op["storey"]):
                    maker=arch.MeshMaker(facade,None)
                    maker.create_window(op)
                    def bounds(kind,mat):
                        vertices=np.array(maker.groups[(kind,mat)]["vertices"])
                        # A single-span eight-point sill has 28 triangles;
                        # the remaining sash/frame pieces are 12-triangle boxes.
                        stride=84 if kind=="sill" else 36
                        self.assertEqual(len(vertices)%stride,0)
                        result=[]
                        for box in vertices.reshape(-1,stride,3):
                            xy=box[:,:2]
                            local=np.column_stack((xy@facade.axes[0],
                                                   xy@facade.outward[0],box[:,2]))
                            result.append((local.min(axis=0),local.max(axis=0)))
                        return result
                    panes=bounds("glass_pane","glass")
                    sashes=bounds("window_sash","wood")+bounds("window_sash_rail","wood")
                    self.assertEqual(len(bounds("window_sash","wood")),2)
                    self.assertEqual(len(bounds("window_sash_rail","wood")),2)
                    mullion,=bounds("mullion","wood")
                    transom,=bounds("transom","wood")
                    self.assertEqual(len(panes),2)
                    self.assertEqual(len(sashes),4)
                    jambs=bounds("window_jamb","stone")
                    sill,=bounds("sill","stone")
                    lintel,=bounds("window_lintel","stone")
                    self.assertEqual(len(jambs),2)
                    # Verify every exterior frame-to-stone connection and
                    # the four wooden corners on the emitted mesh.
                    pairs=[(sashes[0],jambs[0]),(sashes[1],jambs[1]),
                           (sashes[2],sill),(sashes[3],lintel)]
                    pairs += [(side,rail) for side in sashes[:2] for rail in sashes[2:]]
                    for a,b in pairs:
                        overlap=np.minimum(a[1],b[1])-np.maximum(a[0],b[0])
                        self.assertTrue(np.all(overlap>.003),overlap)
                    for i,pane in enumerate(panes):
                        for frame in (sashes[i],sashes[2],sashes[3],mullion,transom):
                            intersection=np.minimum(pane[1],frame[1])-np.maximum(pane[0],frame[0])
                            self.assertTrue(np.all(intersection>.003),
                                            (op["storey"],i,intersection))
                        # Outside glass surface remains behind the wood face.
                        self.assertLess(pane[1][1],sashes[i][1][1]-.20)
                        self.assertAlmostEqual(pane[1][1]-pane[0][1],.020,places=7)
                    self.assertLess(panes[0][1][0],panes[1][0][0])
                    self.assertEqual(maker.proofs["glass_pane_triangles"],24)
                    self.assertEqual(maker.collision,[])


    def test_shop_glazing_and_frames_are_seated_in_stone_surround(self):
        import numpy as np
        origin=arch.ORIGIN[:2]
        for direction in ((1.,0.),(.6,.8)):
            facade=arch.GeoFacade(np.array([origin,origin+16*np.array(direction)]))
            for op in arch.aperture_schedule():
                if op["kind"]!="shop":
                    continue
                with self.subTest(direction=direction,bay=op["bay"]):
                    maker=arch.MeshMaker(facade,None)
                    maker.create_shop(op)
                    def bounds(kind,mat):
                        vertices=np.array(maker.groups[(kind,mat)]["vertices"])
                        self.assertEqual(len(vertices)%36,0)
                        result=[]
                        for box in vertices.reshape(-1,36,3):
                            local=np.column_stack((box[:,:2]@facade.axes[0],
                                                   box[:,:2]@facade.outward[0],box[:,2]))
                            result.append((local.min(axis=0),local.max(axis=0)))
                        return result
                    def connected(a,b):
                        overlap=np.minimum(a[1],b[1])-np.maximum(a[0],b[0])
                        self.assertTrue(np.all(overlap>.003),overlap)
                    glass,=bounds("shop_glazing","glass")
                    frames=bounds("shopframe","wood")
                    jambs=bounds("shop_jamb","trim")
                    head,=bounds("shop_head","trim")
                    plinth,=bounds("shop_plinth","stone")
                    transom,=bounds("shop_transom","wood")
                    mullion,=bounds("shop_mullion","wood")
                    self.assertEqual(len(frames),2)
                    self.assertEqual(len(jambs),2)
                    for frame,jamb in zip(frames,jambs):
                        for part in (jamb,glass,head,plinth,transom):
                            connected(frame,part)
                    for part in (head,plinth,transom,mullion):
                        connected(glass,part)
                    connected(mullion,plinth)
                    connected(mullion,transom)
                    self.assertLess(glass[1][1],frames[0][1][1]-.20)
                    self.assertEqual(maker.proofs["shop_glazing_triangles"],12)
                    self.assertEqual(maker.proofs["shopframe_triangles"],24)
                    self.assertEqual(maker.collision,[])


class PortalPanelTests(unittest.TestCase):
    def test_fixed_upper_panel_closes_portal_above_moving_door(self):
        import numpy as np
        from native_door_plan import TOP, WIDTH
        from shapely.geometry import Polygon
        origin=arch.ORIGIN[:2]
        door,=[op for op in arch.aperture_schedule() if op["kind"]=="door"]
        for direction in ((1.,0.),(.6,.8)):
            with self.subTest(direction=direction):
                facade=arch.GeoFacade(np.array([origin,origin+16*np.array(direction)]))
                maker=arch.MeshMaker(facade,None)
                maker.create_door(door)
                def bounds(kind,mat):
                    vertices=np.array(maker.groups[(kind,mat)]["vertices"])
                    self.assertEqual(len(vertices)%36,0)
                    return [(v.min(axis=0),v.max(axis=0)) for box in vertices.reshape(-1,36,3)
                            for v in [np.column_stack((box[:,:2]@facade.axes[0],
                                                       box[:,:2]@facade.outward[0],box[:,2]))]]
                panel,=bounds("portal_upper_panel","wood")
                jambs=bounds("portal_jamb","trim")
                head,=bounds("portal_head","trim")
                self.assertEqual(len(jambs),2)
                self.assertAlmostEqual(panel[0][2]-TOP,.015,places=7)
                self.assertGreater(panel[1][0]-panel[0][0],WIDTH)
                for frame in (*jambs,head):
                    overlap=np.minimum(panel[1],frame[1])-np.maximum(panel[0],frame[0])
                    self.assertTrue(np.all(overlap>.005),overlap)
                component,=maker.collision
                self.assertEqual(component["kind"],"portal_upper_panel")
                np.testing.assert_allclose(component["limits"],[panel[0][2],panel[1][2]],atol=1e-8)
                self.assertAlmostEqual(Polygon(component["plan"]).area,
                                       (panel[1][0]-panel[0][0])*(panel[1][1]-panel[0][1]),places=7)
                self.assertEqual(maker.proofs["portal_upper_panel_triangles"],12)


class Actual3DModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (OUT / "validation.json").exists():
            arch.build(PILOT, OUT)
        cls.metrics = json.loads((OUT / "validation.json").read_text(encoding="utf-8"))
        cls.source = json.loads((OUT / "dayz-native-source.json").read_text(encoding="utf-8"))["buildings"][0]

    def test_surveyed_geometry_not_moved(self):
        r=self.metrics
        self.assertEqual(r["survey_citygml_id"], "DEBE01YYK00006AF")
        self.assertEqual(r["source_lod2_triangles"], 136)
        self.assertEqual(r["source_street_wall_triangles_removed"], 8)
        self.assertAlmostEqual(r["street_frontage_m"], 15.0318, places=3)
        self.assertEqual(r["survey_height_m"], 22.593)
        self.assertEqual(r["dayz_xyz"], [23565.897,35.886,24657.231])

    def test_apertures_are_real_empty_surveyed_wall_regions(self):
        r=self.metrics
        self.assertEqual(r["real_window_apertures"],18)
        self.assertEqual(r["shop_window_apertures"],4)
        self.assertEqual(r["door_apertures"],1)
        self.assertLess(abs(r["area_conservation_error_m2"]),.025)
        self.assertAlmostEqual(r["remaining_masonry_area_m2"]+r["real_opening_area_m2"],
                               r["surveyed_street_wall_area_m2"],places=2)
        self.assertLess(r["wall_collision_components"],180)
        self.assertGreater(r["internal_masonry_triangles_removed"],0)

    def test_window_reveals_glass_and_pediments_are_3d_meshes(self):
        kinds={part["kind"] for part in self.source["visualSurfaces"]}
        for kind in ("window_jamb","window_sash","window_sash_rail","glass_pane","shop_mullion",
                     "continuous_cornice","pediment_left","pediment_right"):
            self.assertIn(kind,kinds)
        for name in ("static_wood_door","door_kickplate","door_handle"):
            self.assertNotIn(name,kinds)  # dynamic door added after MLOD source export
        self.assertFalse(self.metrics["native_static_leaf_collision"])
        self.assertIn("rainwater_pipe",kinds)
        self.assertIn("rainwater_bracket",kinds)
        self.assertEqual(self.metrics["inferred_metal_downpipes"],2)
        self.assertNotIn("photo_skin",kinds)
        self.assertFalse(self.metrics["source_photo_used_as_texture"])
        self.assertFalse(self.metrics["native_game_runtime_validated"])

    def test_exported_pilaster_end_caps_do_not_overlap_masonry_or_bands(self):
        import numpy as np
        from shapely.geometry import Polygon

        def triangles(kind):
            surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]==kind]
            self.assertTrue(surfaces, kind)
            return np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                   for s in surfaces])

        def normals(t):
            n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])
            lengths=np.linalg.norm(n,axis=1)
            self.assertTrue(np.all(lengths>1e-10))
            return n/lengths[:,None]

        # CI 157: 0.4656 m² shaft/wall, 0.04 m² bands/wall,
        # and 0.134 m² shaft/bands at the clipped street end.
        for ka,kb in (("ground_pilaster","masonry"),
                      ("pilaster_boss","masonry"),
                      ("ground_pilaster","pilaster_boss")):
            with self.subTest(a=ka,b=kb):
                a,b=triangles(ka),triangles(kb)
                na,nb=normals(a),normals(b)
                area=0.
                for t,n in zip(a,na):
                    axis=int(np.argmax(np.abs(n)))
                    pa=Polygon(np.delete(t,axis,axis=1))
                    candidates=np.flatnonzero((nb@n>.99999)&
                       (np.max(np.abs((b-t[0])@n),axis=1)<1e-6))
                    for j in candidates:
                        area+=pa.intersection(Polygon(np.delete(b[j],axis,axis=1))).area/abs(n[axis])
                self.assertLess(area,1e-7)

    def test_exported_cornices_have_no_equal_facing_coplanar_overlap(self):
        import numpy as np
        from shapely.geometry import Polygon
        surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]=="continuous_cornice"]
        self.assertEqual(len(surfaces),2)
        triangles=np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                  for s in surfaces])
        normals=np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
        lengths=np.linalg.norm(normals,axis=1)
        self.assertTrue(np.all(lengths>1e-10))
        normals/=lengths[:,None]
        area=0.
        for i,a in enumerate(triangles):
            n=normals[i]
            axis=int(np.argmax(np.abs(n)))
            pa=Polygon(np.delete(a,axis,axis=1))
            candidates=np.flatnonzero((normals[i+1:]@n>.99999)&
                       (np.max(np.abs((triangles[i+1:]-a[0])@n),axis=1)<1e-6))+i+1
            for j in candidates:
                area+=pa.intersection(Polygon(np.delete(triangles[j],axis,axis=1))).area/abs(n[axis])
        # CI 156: 1.216418935 m², including the two lower back/end caps.
        self.assertLess(area,1e-7)

    def test_exported_rainwater_clamps_are_connected_to_survey_wall(self):
        import numpy as np
        _,_,front,_,_=arch.validate_input(PILOT)
        facade=arch.GeoFacade(front)
        parts={}
        for kind in ("rainwater_pipe","rainwater_bracket","rainwater_wall_anchor"):
            surface=next(s for s in self.source["visualSurfaces"] if s["kind"]==kind)
            self.assertFalse(surface["omitInFarLod"])
            mesh=trimesh.Trimesh(vertices=surface["vertices"],faces=surface["faces"],process=False)
            parts[kind]=list(face_components(mesh))
            self.assertTrue(all(p.is_volume for p in parts[kind]))
        self.assertEqual(len(parts["rainwater_pipe"]),2)
        self.assertEqual(len(parts["rainwater_bracket"]),10)
        self.assertEqual(len(parts["rainwater_wall_anchor"]),10)
        for u in (.57,facade.length-.48):
            j=facade.segment(u)
            origin=facade.point(u,0,0,j)[:2]
            for z in (1.4,4.35,7.3,10.25,13.2):
                for kind,expected,vertical in (("rainwater_bracket",(.138,.285),(0,.053)),
                                      ("rainwater_wall_anchor",(-.020,.150),(.002,.051))):
                    matched=[]
                    for part in parts[kind]:
                        xy=part.vertices[:,:2]-origin
                        lateral=xy@facade.axes[j]
                        if np.max(np.abs(lateral))<.08 and abs(part.bounds[0,2]-(z+vertical[0]))<1e-6:
                            depths=xy@facade.outward[j]
                            # Reject the other pipe even on a nearly straight facade.
                            if abs(depths.mean())<.4:
                                matched.append((depths.min(),depths.max()))
                                # CI 158: 0.0096 m² coplanar top/bottom overlap.
                                # Both caps must remain strictly inset for the anchor.
                                np.testing.assert_allclose(part.bounds[:,2],
                                    (z+vertical[0],z+vertical[1]),atol=1e-7,rtol=0)
                    self.assertEqual(len(matched),1,(kind,u,z))
                    np.testing.assert_allclose(matched[0],expected,atol=1e-7,rtol=0)

    def test_exported_pediments_have_consistent_outward_winding(self):
        for kind in ("pediment_left","pediment_right"):
            surfaces=[part for part in self.source["visualSurfaces"] if part["kind"]==kind]
            self.assertEqual(len(surfaces),1)
            surface=surfaces[0]
            mesh=trimesh.Trimesh(vertices=surface["vertices"],faces=surface["faces"],process=False)
            self.assertTrue(mesh.is_watertight, f"{kind} has open or non-manifold edges")
            self.assertTrue(mesh.is_winding_consistent, f"{kind} has inconsistent winding")
            components=list(face_components(mesh))
            self.assertEqual(len(components),6)
            for beam in components:
                self.assertEqual(len(beam.faces),12)
                self.assertTrue(beam.is_volume, f"{kind} has inverted or open faces")

    def test_exported_pediment_apices_share_four_exact_corners(self):
        groups={}
        for kind in ("pediment_left","pediment_right"):
            surface=next(p for p in self.source["visualSurfaces"] if p["kind"]==kind)
            mesh=trimesh.Trimesh(vertices=surface["vertices"],faces=surface["faces"],process=False)
            groups[kind]=list(face_components(mesh))
        for left in groups["pediment_left"]:
            lv={tuple(round(float(x),7) for x in p) for p in left.vertices}
            matches=[]
            for right in groups["pediment_right"]:
                rv={tuple(round(float(x),7) for x in p) for p in right.vertices}
                common=lv & rv
                if common:
                    matches.append(common)
            self.assertEqual(len(matches),1)
            self.assertEqual(len(matches[0]),4)

    def test_full_pbr_texture_set_is_generated(self):
        for material in arch.MATERIALS:
            for suffix in ("_co.png","_nohq.png","_roughness.png","_metallic_roughness.png"):
                self.assertTrue((OUT/"materials"/(material+suffix)).is_file())

    def test_every_native_material_has_normal_mapping(self):
        finishes=[p for p in self.source["visualSurfaces"] if "detailFinish" in p]
        facades=[p for p in self.source["visualSurfaces"] if p.get("tileFacade")]
        self.assertTrue(finishes and facades)
        self.assertTrue(all(p.get("finishNormal") for p in finishes))
        self.assertTrue(all(p.get("facadeNormal") for p in facades))
        self.assertFalse(any(p.get("finishNormal") for p in facades))
        self.assertFalse(any(p.get("facadeNormal") for p in finishes))

    def test_courtyard_glazing_and_stiles_have_positive_seating(self):
        # Check all 24 openings in the actual native source, including both
        # surveyed facade orientations. Each prism emits eight unique points.
        import numpy as np
        source = json.loads((OUT/"dayz-native-source.json").read_text())["buildings"][0]
        groups = {}
        for surface in source["visualSurfaces"]:
            if surface["kind"] in ("courtyard_glass", "courtyard_sash", "courtyard_sash_rail", "courtyard_jamb", "courtyard_sill"):
                groups[surface["kind"]] = np.asarray(surface["vertices"]).reshape(-1,8,3)
        i = 0
        for wall in self.metrics["courtyard_facades"]:
            a,b = np.asarray(wall["wall_outer_edge_local_m"])
            axis = (b-a)/np.linalg.norm(b-a)
            normal = np.asarray(wall["outward_local_xy"])
            def bounds(boxes):
                xy = boxes[:,:,:2]-a
                local = np.stack((xy@axis,xy@normal,boxes[:,:,2]),axis=-1)
                return [(p.min(axis=0),p.max(axis=0)) for p in local]
            for opening in wall["opening_boxes_local_uz"]:
                with self.subTest(opening=i):
                    panes = bounds(groups["courtyard_glass"][2*i:2*i+2])
                    rails_and_stiles = (bounds(groups["courtyard_sash_rail"][2*i:2*i+2])
                                        + bounds(groups["courtyard_sash"][3*i:3*i+3]))
                    jambs = bounds(groups["courtyard_jamb"][2*i:2*i+2])
                    sill, = bounds(groups["courtyard_sill"][i:i+1])
                    bottom,top,left,center,right = rails_and_stiles
                    connections = [(panes[0],left),(panes[0],center),
                                   (panes[1],center),(panes[1],right),
                                   (left,jambs[0]),(right,jambs[1]),(bottom,sill)]
                    connections += [(p,r) for p in panes for r in (bottom,top)]
                    connections += [(s,r) for s in (left,center,right) for r in (bottom,top)]
                    for first,second in connections:
                        overlap = np.minimum(first[1],second[1])-np.maximum(first[0],second[0])
                        self.assertTrue(np.all(overlap>.003), (i,overlap))
                    self.assertLess(panes[0][1][0],panes[1][0][0])
                    for pane in panes:
                        self.assertAlmostEqual(pane[1][1]-pane[0][1],.011,places=7)
                        self.assertLess(pane[1][1],center[1][1]-.20)
                i += 1
        self.assertEqual(i,24)
        self.assertEqual(len(groups["courtyard_glass"]),48)
        self.assertEqual(len(groups["courtyard_sash"]),72)
        self.assertEqual(len(groups["courtyard_sash_rail"]),48)

    def test_courtyard_windows_have_real_holes_and_exposure(self):
        import numpy as np
        from shapely.geometry import Point, Polygon
        self.assertEqual(len(self.metrics["courtyard_facades"]),2)
        self.assertEqual(self.metrics["courtyard_window_apertures_inferred"],24)
        kinds={part["kind"] for part in self.source["visualSurfaces"]}
        self.assertTrue({"courtyard_masonry","courtyard_reveal","courtyard_sash","courtyard_sash_rail",
                         "courtyard_glass","courtyard_sill"}<=kinds)
        for wall in self.metrics["courtyard_facades"]:
            self.assertAlmostEqual(wall["wall_area_m2"],
                                   wall["masonry_area_m2"]+wall["opening_area_m2"],places=3)
            a,b=np.asarray(wall["wall_outer_edge_local_m"]);axis=(b-a)/np.linalg.norm(b-a)
            normal=np.asarray(wall["outward_local_xy"])
            for u,lo,v,hi in wall["opening_boxes_local_uz"]:
                xy=a+axis*(u+v)*.5-normal*.11
                z=(lo+hi)*.5
                for poly,limits in zip(self.source["collisionComponents"],self.source["collisionLimits"]):
                    if limits[0]<z<limits[1]:
                        self.assertFalse(Polygon(poly).buffer(-.001).covers(Point(xy)),
                                         "Court aperture filled by an old wall collider")

    def test_weathering_uses_independent_relief_and_gloss(self):
        import numpy as np
        from PIL import Image
        data=json.loads((OUT/"materials/weathering.json").read_text())
        from weathered_materials import ROOF_COLUMNS, ROOF_COURSES
        self.assertEqual(data["version"],3)
        self.assertEqual(data["roof_columns"],ROOF_COLUMNS)
        self.assertEqual(data["roof_courses"],ROOF_COURSES)
        self.assertEqual(data["roof_courses"] % 2,0)
        self.assertGreater(data["materials"]["roof"]["relief_range_mm"],0)
        self.assertEqual(data["brick_width_mm"],250)
        self.assertGreater(data["materials"]["brick"]["albedo_stddev"],10)
        self.assertEqual(data["materials"]["glass"]["relief_range_mm"],0)
        self.assertGreater(data["materials"]["plaster"]["relief_range_mm"],0)
        glass=np.asarray(Image.open(OUT/"materials/glass_nohq.png"))
        self.assertTrue(np.all(glass[:,:,2]==255))
        self.assertLess(self.metrics["wall_collision_components"],180)

    def test_ground_floor_is_a_real_fitted_walkable_interior(self):
        fit=self.metrics["ground_floor_fitout"]
        self.assertEqual(fit["ground_part_count"],3)
        self.assertAlmostEqual(fit["surveyed_ground_area_m2"],329.53955,places=3)
        self.assertAlmostEqual(fit["surveyed_ground_area_m2"],fit["ground_support_area_m2"],places=4)
        self.assertLess(fit["source_footprint_difference_m2"],.005)
        self.assertEqual(fit["open_internal_doorways"],4)
        self.assertEqual(len(fit["verified_ground_routes"]),5)
        self.assertGreater(fit["connected_clear_centre_area_m2"],75)
        self.assertEqual(len(self.source["floorCollisionSlabs"]),fit["floor_slab_triangles"]+fit["ceiling_slab_triangles"]+fit["upper_storey"]["upper_ceiling_triangles"])
        self.assertEqual(self.source["interior"]["walkableProbeXYZ"],fit["walkableProbeXYZ"])
        kinds={part["kind"] for part in self.source["visualSurfaces"]}
        self.assertTrue({"interior_ground_floor","interior_ceiling","interior_partition","shop_counter_body",
                         "interior_door_frame","interior_shelf_board","interior_bench_seat"}<=kinds)
        self.assertGreaterEqual(fit["interior_collision_parts"],20)

    def test_upper_floor_has_real_opening_and_continuous_roadway(self):
        import numpy as np
        from shapely.geometry import Polygon, Point
        from shapely import union_all
        u=self.metrics["ground_floor_fitout"]["upper_storey"]
        self.assertEqual(u["stair_flights"],2)
        self.assertEqual(u["visual_treads"],26)
        self.assertLessEqual(u["roadway_grade"],.28)
        self.assertAlmostEqual(u["floor_top_m"],3.84)
        self.assertGreater(u["upper_floor_area_m2"],120)
        hole=Polygon(u["stair_opening_local_xy"])
        slab=union_all([Polygon([p[:2] for p in s["top"]])
                        for s in self.source["floorCollisionSlabs"]
                        if abs(s["top"][0][2]-3.84)<1e-5])
        self.assertLess(slab.intersection(hole).area,.0001)
        road=self.source["roadway"]
        for p in u["route_local_xyz"]:
            covered=False
            for face in road["faces"]:
                pts=np.asarray([road["vertices"][i] for i in face])
                if not Polygon(pts[:,:2]).buffer(.00001).covers(Point(p[:2])):continue
                xyz=np.linalg.solve(np.c_[pts[:,:2],np.ones(3)],pts[:,2])
                if abs(np.dot(xyz,[p[0],p[1],1])-p[2])<.0001:
                    covered=True
                    break
            self.assertTrue(covered,"Stair route point not supported at correct height")
        kinds={part["kind"] for part in self.source["visualSurfaces"]}
        self.assertTrue({"stair_tread","stair_mid_landing","stair_guard_wall","upper_room_ceiling"}<=kinds)

    def test_runtime_stairway_samples_cover_both_flights_and_upper_floor(self):
        import copy
        import importlib.util
        spec=importlib.util.spec_from_file_location("mapped_accept",ROOT/"tools/dayz_pipeline/runtime/accept.py")
        accept=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(accept)
        road=self.source["roadway"]
        triangles=[[road["vertices"][i] for i in face] for face in road["faces"]]
        samples=accept.upper_roadway_samples(self.source,triangles)
        self.assertGreater(len(samples),30)
        self.assertAlmostEqual(samples[0][2],.04)
        self.assertAlmostEqual(samples[-1][2],3.84)
        self.assertTrue(all(accept.supported_roadway(p,triangles) for p in samples))
        broken=copy.deepcopy(self.source)
        broken["interior"]["upperFloors"][0]["route_local_xyz"][2][2]+=.5
        with self.assertRaises(ValueError):
            accept.upper_roadway_samples(broken,triangles)
        with self.assertRaises(ValueError):
            accept.upper_roadway_samples(self.source,[t for t in triangles if max(p[2] for p in t)<1])
        # A slope is not a flat floor: the same XY at the wrong height fails.
        ramp=[[[0,0,0],[2,0,1],[0,2,0]]]
        self.assertTrue(accept.supported_roadway([1,.5,.5],ramp))
        self.assertFalse(accept.supported_roadway([1,.5,0],ramp))

    def test_exact_courtyard_upper_collision(self):
        self.assertGreater(len(self.source["wallCollisionSlabs"]),0)
        self.assertEqual(len(self.source["wallCollisionSlabs"]),self.metrics["exact_upper_wall_collision_triangles"])
        for w in self.metrics["courtyard_facades"]:
            self.assertLess(w["collision_cross_section_error_m2"],.005)
            self.assertEqual(w["collision_top_underfill_upper_bound_m"],0)
        for s in self.source["wallCollisionSlabs"]:
            self.assertTrue(all(p[2]>=20-.0001 for p in s["front"]))
            self.assertAlmostEqual(s["thickness"],.27,places=4)

    def test_visual_lod_policy_keeps_all_exterior_geometry(self):
        self.assertEqual(self.source["visualLodPolicy"],
                         {"explicitFoundation":True,"mergeNearCoplanar":True})
        selected={s["kind"] for s in self.source["visualSurfaces"] if s.get("omitInFarLod")}
        self.assertEqual(selected,{"interior_baseboard","shop_counter_trim",
                         "interior_shelf_side","interior_shelf_back","interior_shelf_board",
                         "interior_bench_seat","interior_bench_support"})
        self.assertTrue(self.source["floorCollisionSlabs"])
        self.assertFalse(any(s.get("omitInFarLod") for s in self.source["visualSurfaces"]
                             if s["kind"] in {"masonry","wall_original","roof_original","window_sash","window_sash_rail","courtyard_sash_rail",
                                              "courtyard_glass","interior_ground_floor","interior_ceiling"}))

    def test_exported_shop_sections_have_no_coincident_internal_caps(self):
        import numpy as np
        kinds={"shop_plinth","shop_transom","shop_mullion"}
        seen=set()
        found=set()
        for surface in self.source["visualSurfaces"]:
            kind=surface["kind"]
            if kind not in kinds:
                continue
            found.add(kind)
            vertices=np.round(surface["vertices"],5)
            for face in surface["faces"]:
                key=(kind,tuple(sorted(tuple(vertices[i]) for i in face)))
                self.assertNotIn(key,seen)
                seen.add(key)
        self.assertEqual(found,kinds)

    def test_exported_window_trim_has_joined_survey_vertices(self):
        # The surveyed facade crosses three sill sections, three casing
        # sections and one pediment base. Each joined span removes four
        # internal cap triangles without dropping the outside shell.
        # Eight-point drip-groove profile: 18 * 28 + 3 * 16 triangles.
        expected={"sill":552,"window_casing":456,"pediment_base":80}
        counts={kind:0 for kind in expected}
        for surface in self.source["visualSurfaces"]:
            kind=surface["kind"]
            if kind in counts:
                counts[kind]+=len(surface["faces"])
        self.assertEqual(counts,expected)

    def test_exported_shop_glazing_has_joined_survey_vertex(self):
        # Four display panes, one crosses a survey vertex. Remove only
        # the two hidden cap quads at the joint (60 -> 56 triangles).
        surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]=="shop_glazing"]
        self.assertEqual(sum(len(s["faces"]) for s in surfaces),56)
        self.assertTrue(all(s["materialName"]=="glass" for s in surfaces))

    def test_shop_glazing_has_no_coplanar_overlap_with_wood_caps(self):
        import numpy as np
        from shapely.geometry import Polygon

        def triangles(kind):
            surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]==kind]
            self.assertTrue(surfaces)
            return np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                   for s in surfaces])

        glazing=triangles("shop_glazing")
        self.assertEqual(len(glazing),56)
        for kind,count in (("shopframe",96),("shop_mullion",56),("shop_transom",56)):
            with self.subTest(kind=kind):
                other=triangles(kind)
                self.assertEqual(len(other),count)
                total=0.
                for a in glazing:
                    n=np.cross(a[1]-a[0],a[2]-a[0])
                    n/=np.linalg.norm(n)
                    axis=int(np.argmax(np.abs(n)))
                    pa=Polygon(np.delete(a,axis,axis=1))
                    for c in other:
                        if np.max(np.abs((c-a[0])@n))>1e-6:
                            continue
                        m=np.cross(c[1]-c[0],c[2]-c[0])
                        m/=np.linalg.norm(m)
                        if float(n@m)<.99999:
                            continue
                        total+=pa.intersection(Polygon(np.delete(c,axis,axis=1))).area/abs(n[axis])
                # CI 155: 0.01344 + 0.00504 + 0.00672 m².
                self.assertLess(total,1e-7)

    def test_exported_shop_head_and_sign_band_have_joined_survey_vertex(self):
        # Four shop bays; one crosses a survey vertex. Both continuous
        # trim sections lose four internal cap triangles (60 -> 56).
        expected={"shop_head":56,"shop_sign_band":56}
        counts={kind:0 for kind in expected}
        for surface in self.source["visualSurfaces"]:
            kind=surface["kind"]
            if kind in counts:
                counts[kind]+=len(surface["faces"])
        self.assertEqual(counts,expected)

    def test_shop_sign_band_and_arcade_frieze_have_no_coplanar_overlap(self):
        import numpy as np
        from shapely.geometry import Polygon

        def triangles(kind):
            surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]==kind]
            self.assertTrue(surfaces)
            return np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                   for s in surfaces])

        sign=triangles("shop_sign_band")
        frieze=triangles("arcade_frieze")
        self.assertEqual(len(sign),56)
        self.assertEqual(len(frieze),72)
        total=0.
        for a in sign:
            n=np.cross(a[1]-a[0],a[2]-a[0])
            n/=np.linalg.norm(n)
            axis=int(np.argmax(np.abs(n)))
            pa=Polygon(np.delete(a,axis,axis=1))
            for b in frieze:
                if np.max(np.abs((b-a[0])@n))>1e-6:
                    continue
                m=np.cross(b[1]-b[0],b[2]-b[0])
                m/=np.linalg.norm(m)
                if float(n@m)<.99999:
                    continue
                total+=pa.intersection(Polygon(np.delete(b,axis,axis=1))).area/abs(n[axis])
        # The previous artifact had 0.2886 m² of equal-facing overlap.
        self.assertLess(total,1e-7)

    def test_shop_transom_has_no_coplanar_overlap_with_stiles_or_mullions(self):
        import numpy as np
        from shapely.geometry import Polygon

        def triangles(kind):
            surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]==kind]
            self.assertTrue(surfaces)
            return np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                   for s in surfaces])

        transoms=triangles("shop_transom")
        self.assertEqual(len(transoms),56)
        for kind,count in (("shopframe",96),("shop_mullion",56)):
            with self.subTest(kind=kind):
                other=triangles(kind)
                self.assertEqual(len(other),count)
                total=0.
                for a in transoms:
                    n=np.cross(a[1]-a[0],a[2]-a[0])
                    n/=np.linalg.norm(n)
                    axis=int(np.argmax(np.abs(n)))
                    pa=Polygon(np.delete(a,axis,axis=1))
                    for b in other:
                        if np.max(np.abs((b-a[0])@n))>1e-6:
                            continue
                        m=np.cross(b[1]-b[0],b[2]-b[0])
                        m/=np.linalg.norm(m)
                        if float(n@m)<.99999:
                            continue
                        total+=pa.intersection(Polygon(np.delete(b,axis,axis=1))).area/abs(n[axis])
                # Prior artifact: 0.0288 m² at the stiles, 0.0036 at mullions.
                self.assertLess(total,1e-7)

    def test_portal_head_and_jamb_have_no_coplanar_overlap(self):
        import numpy as np
        from shapely.geometry import Polygon

        def triangles(kind):
            surfaces=[s for s in self.source["visualSurfaces"] if s["kind"]==kind]
            self.assertTrue(surfaces)
            return np.concatenate([np.asarray(s["vertices"])[np.asarray(s["faces"])]
                                   for s in surfaces])

        sign=triangles("portal_head")
        frieze=triangles("portal_jamb")
        self.assertEqual(len(sign),20)
        self.assertEqual(len(frieze),24)
        total=0.
        for a in sign:
            n=np.cross(a[1]-a[0],a[2]-a[0])
            n/=np.linalg.norm(n)
            axis=int(np.argmax(np.abs(n)))
            pa=Polygon(np.delete(a,axis,axis=1))
            for b in frieze:
                if np.max(np.abs((b-a[0])@n))>1e-6:
                    continue
                m=np.cross(b[1]-b[0],b[2]-b[0])
                m/=np.linalg.norm(m)
                if float(n@m)<.99999:
                    continue
                total+=pa.intersection(Polygon(np.delete(b,axis,axis=1))).area/abs(n[axis])
        # The previous artifact had 0.2080 m² of equal-facing overlap.
        self.assertLess(total,1e-7)

    def test_exported_portal_trim_is_joined_without_modifying_collision_panel(self):
        # The lintel and threshold each cross one surveyed vertex.
        # The fixed upper panel is collision-bearing and remains segmented.
        expected={"portal_head":20,"threshold":20,"portal_upper_panel":24}
        counts={kind:0 for kind in expected}
        for surface in self.source["visualSurfaces"]:
            kind=surface["kind"]
            if kind in counts:
                counts[kind]+=len(surface["faces"])
        self.assertEqual(counts,expected)

    def test_native_source_has_separate_collision_and_roof(self):
        b=self.source
        self.assertEqual(len(b["collisionComponents"]),len(b["collisionLimits"]))
        self.assertGreater(len(b["roofCollisionSlabs"]),10)
        for limits in b["collisionLimits"]:
            self.assertLess(limits[0],limits[1])
        for surface in b["visualSurfaces"]:
            self.assertTrue(surface["faces"] and len(surface["color"])==4)
            self.assertTrue(all(0<=c<=1 for c in surface["color"]))
            self.assertTrue(all(0<=k<len(surface["vertices"])
                                for face in surface["faces"] for k in face))

    def test_roadway_and_native_vertex_budget(self):
        floor=self.source["roadway"]
        self.assertEqual(floor["surface"],r"dz\surfaces\data\roadway\concrete_ext.paa")
        self.assertGreaterEqual(len(floor["faces"]),12)
        self.assertTrue(any(abs(p[2]-.04)<1e-5 for p in floor["vertices"]))
        self.assertTrue(any(abs(p[2]-3.84)<1e-5 for p in floor["vertices"]))
        before=3*self.metrics["visual_triangles"]
        actual=sum(len(mesh["vertices"]) for mesh in self.source["visualSurfaces"])
        self.assertLess(actual,before*.35)
        self.assertEqual(actual,self.metrics["native_visual_unique_vertices"])

    def test_openings_are_not_filled_by_wall_collision(self):
        from shapely.geometry import Point, Polygon
        info=arch.load_manifest(Path(__file__).with_name("sophienstrasse5_architecture.json"))
        _,_,front,_,_=arch.validate_input(PILOT)
        facade=arch.GeoFacade(front)
        for op in info["opening_features"]:
            u=(op["u0"]+op["u1"])/2
            z=(op["z0"]+op["z1"])/2
            probe=facade.xyz(u,z,-.11)[:2]
            for polygon,limits in zip(self.source["collisionComponents"],self.source["collisionLimits"]):
                if limits[0] < z < limits[1] and Polygon(polygon).buffer(-.001).covers(Point(probe)):
                    self.fail(f"Collision blocks {op['kind']} opening at {u:.3f}m, height {z:.3f}m")

    def test_architecture_evidence_is_separate_and_checked(self):
        info=arch.load_manifest(Path(__file__).with_name("sophienstrasse5_architecture.json"))
        self.assertEqual(info["building_id"],arch.ID)
        self.assertEqual(len(info["opening_features"]),23)
        self.assertTrue(arch.validate_openings(info["opening_features"],self.metrics["street_frontage_m"]))

    def test_glb_contains_3d_parts_not_a_wallpaper_quad(self):
        scene=trimesh.load(OUT/"sophienstrasse5-real-geometry.glb",
                           force="scene",process=False)
        self.assertGreaterEqual(len(scene.geometry),30)
        for kind in ("masonry_brick","window_jamb_stone","window_sash_wood","window_sash_rail_wood","courtyard_sash_rail_wood",
                     "glass_pane_glass","pediment_left_stone"):
            self.assertIn(kind,scene.geometry)
        self.assertGreater(sum(len(g.faces) for g in scene.geometry.values()),4000)


if __name__=="__main__":
    unittest.main()
