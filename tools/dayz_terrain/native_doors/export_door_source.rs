//! Add one original native door to a verified, terrain-adapted Berlin MLOD.

use anyhow::{anyhow, ensure, Context, Result};
use dayzmake_core::p3d::{Face, Point, Tagg, Vertex, LOD, P3D};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    env, fs,
    path::{Path, PathBuf},
};

const BASE_SHA: &str = "f8b8cb113e132c622c775e8f9ca6b428f383e19c71e3a790defab2a3f1a7122a";
const BASE_GEO_SHA: &str = "f82f44822caa39c07d6e576287f19f7302ee1dfc47ec3d4577fc3c74f459d908";
const NAME: &str = "berlin_debe01yyk0002lsg";
const HAUS_HUTH_ID: &str = "DEBE01YYK0002LW7";
const HAUS_HUTH_NAME: &str = "berlin_debe01yyk0002lw7";
const TILE: &str = "lod2_389_5818";
const SELECTION: &str = "door1";
const AXIS: &str = "door1_axis";
const SOUND: &str = "door1_action";
const GEOMETRY: f32 = 1e13;
const MEMORY: f32 = 1e15;
const ROADWAY: f32 = 3e15;
const VIEW: f32 = 6e15;
const FIRE: f32 = 7e15;
const COLOR: &str = "#(argb,8,8,3)color(0.25,0.16,0.09,1,CO)";

type Coord = [f32; 3];

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn array<const N: usize>(value: &Value) -> Result<[f32; N]> {
    let rows = value.as_array().context("Coordinate must be an array")?;
    ensure!(rows.len() == N, "Wrong coordinate dimensions");
    let mut result = [0.; N];
    for (out, number) in result.iter_mut().zip(rows) {
        *out = number
            .as_f64()
            .filter(|n| n.abs() < 100.)
            .context("Invalid local coordinate")? as f32;
    }
    Ok(result)
}

fn engine([e, n, h]: Coord) -> Coord {
    [e, h, n]
}

fn point([x, y, z]: Coord) -> Point {
    let mut p = Point::new();
    p.coords = (x, y, z);
    p
}

fn normalized(a: Coord, b: Coord, c: Coord) -> Result<(f32, f32, f32)> {
    let [x, y, z]: Coord = std::array::from_fn(|i| b[i] - a[i]);
    let [u, v, w]: Coord = std::array::from_fn(|i| c[i] - a[i]);
    let (a, b, c) = (y * w - z * v, z * u - x * w, x * v - y * u);
    let length = (a * a + b * b + c * c).sqrt();
    ensure!(length > 0.0001, "Door face is degenerate");
    Ok((a / length, b / length, c / length))
}

fn read_mlod(bytes: &[u8]) -> Result<P3D> {
    let mut input = bytes;
    P3D::read(&mut input).map_err(|error| anyhow!("{error}"))
}

struct Door {
    detail_textures: BTreeSet<String>,
    surface: Option<(String, String)>,
    vertices: [Coord; 8],
    memory: [Coord; 4],
}

impl Door {
    fn parse(plan: &Value, id: &str, name: &str, tile: &str) -> Result<Self> {
        let native_path = format!(r"riffy\berlinfull\models\city\{tile}\{name}.p3d");
        ensure!(
            plan["version"] == 1
                && plan["id"] == id
                && plan["name"] == name
                && plan["className"] == format!("Land_{name}")
                && plan["nativeModelPath"] == native_path
                && plan["selection"] == SELECTION
                && plan["localAxisOrder"] == "east_north_up_m"
                && plan["openRadians"] == std::f64::consts::FRAC_PI_2
                && plan["proof"]["nativeAnimationTested"] == false
                && plan["proof"]["sweptWallClearanceM"]
                    .as_f64()
                    .is_some_and(|v| v > 0.),
            "Plan is not a verified Berlin door fixture"
        );
        let [bottom, top] = array(&plan["bounds"])?;
        ensure!(
            (1.95..=2.18).contains(&(top - bottom)),
            "Door height disagrees with the source opening"
        );
        let corners = plan["slabCornersHorizontal"]
            .as_array()
            .context("Missing slab corners")?;
        ensure!(corners.len() == 4, "Expected four ordered slab corners");
        let mut vertices = [[0.; 3]; 8];
        for (i, corner) in corners.iter().enumerate() {
            let [e, n] = array(corner)?;
            vertices[i] = engine([e, n, bottom]);
            vertices[4 + i] = engine([e, n, top]);
        }
        let hinge = [
            engine(array(&plan["hinge"][0])?),
            engine(array(&plan["hinge"][1])?),
        ];
        let mid = [
            (vertices[0][0] + vertices[1][0]) / 2.,
            (vertices[0][2] + vertices[1][2]) / 2.,
        ];
        ensure!(
            hinge[0][0] == hinge[1][0]
                && hinge[0][2] == hinge[1][2]
                && hinge[0][1] == bottom
                && hinge[1][1] == top
                && (hinge[0][0] - mid[0]).abs() < 1e-5
                && (hinge[0][2] - mid[1]).abs() < 1e-5,
            "The memory axis is not vertical at the door hinge"
        );
        let memory = [
            hinge[0],
            hinge[1],
            engine(array(&plan["sound"])?),
            engine(array(&plan["widget"])?),
        ];
        let width = ((vertices[1][0] - vertices[2][0]).powi(2)
            + (vertices[1][2] - vertices[2][2]).powi(2))
        .sqrt();
        let thickness = ((vertices[0][0] - vertices[1][0]).powi(2)
            + (vertices[0][2] - vertices[1][2]).powi(2))
        .sqrt();
        ensure!(
            (width - 1.266).abs() < 1e-4 && (thickness - 0.055).abs() < 1e-4,
            "Door slab dimensions differ from the checked geometry"
        );
        let mut detail_textures = BTreeSet::new();
        if let Some(textures) = plan.get("movingDoorTextures") {
            let stem = native_path.trim_end_matches(".p3d");
            for raw in textures.as_array().context("Invalid door detail textures")? {
                let path = raw.as_str().context("Invalid door texture name")?;
                ensure!(["wood", "metal", "glass"].iter().any(|key| path == format!("{stem}_door_{key}_co.paa")),
                        "Door detail outside approved leaf material slots");
                detail_textures.insert(path.to_string());
            }
        }
        // Only this mapped pilot stages the full wood CO/NOHQ/SMDI family.
        // Keep the other legacy fixtures independent of these asset paths.
        let surface = (id == "DEBE01YYK00006AF").then(|| Self::wood_surface(&native_path));
        let door = Self { vertices, memory, detail_textures, surface };
        door.verify_convex()?;
        Ok(door)
    }

    fn wood_surface(native_path: &str) -> (String, String) {
        let stem = native_path.trim_end_matches(".p3d");
        (format!("{stem}_finish_wood_co.paa"), format!("{stem}_finish_wood_facade.rvmat"))
    }

    fn apply_surface(&self, face: &mut Face) {
        if let Some((texture, material)) = &self.surface {
            face.texture = texture.clone();
            face.material = material.clone();
        } else {
            face.texture = COLOR.to_owned();
        }
    }

    // Only the mapped pilot's near visual LOD has recessed wooden panels.
    // The recess stays inside the measured slab and therefore its swept
    // collision envelope. Far, legacy, and all collision LODs stay boxes.
    // Each face retains its parent rectangle for continuous material UVs.
    fn leaf_mesh(&self, resolution: f32) -> Result<(Vec<Coord>, Vec<([usize; 4], [usize; 4])>)> {
        let mut points = self.vertices.to_vec();
        let mut faces = Vec::new();
        for (i, order) in Self::face_order().into_iter().enumerate() {
            if resolution != 1. || self.surface.is_none() || ![3, 5].contains(&i) {
                faces.push((order, order));
                continue;
            }
            let [a, b, c, _] = order.map(|j| points[j]);
            // MLOD winding is inward, so this is a recess, not a protrusion.
            let (nx, ny, nz) = normalized(a, b, c)?;
            let n = [nx, ny, nz];
            let center: Coord = std::array::from_fn(|k| {
                order.iter().map(|&j| points[j][k]).sum::<f32>() / 4.
            });
            let first = points.len();
            for j in order {
                let p = points[j];
                points.push(std::array::from_fn(|k| {
                    p[k] * 0.82 + center[k] * 0.18 + n[k] * 0.008
                }));
            }
            let inner = [first, first + 1, first + 2, first + 3];
            for j in 0..4 {
                let next = (j + 1) % 4;
                faces.push(([order[j], order[next], inner[next], inner[j]], order));
            }
            faces.push((inner, order));
        }
        Ok((points, faces))
    }

    // Project every child of a panel onto the same 2 m parent texture
    // coordinates, preserving grain continuity across the recessed border.
    fn face_uvs(&self, points: &[Coord], order: [usize; 4], parent: [usize; 4], visible: bool) -> [(f32, f32); 4] {
        if !visible || self.surface.is_none() {
            return [(0., 0.), (0., 1.), (1., 1.), (1., 0.)];
        }
        let origin = points[parent[0]];
        let axis = |j: usize| -> Coord {
            let d: Coord = std::array::from_fn(|k| points[parent[j]][k] - origin[k]);
            let length = d.iter().map(|v| v * v).sum::<f32>().sqrt();
            d.map(|v| v / length)
        };
        let (u, v) = (axis(3), axis(1));
        order.map(|j| {
            let project = |axis: Coord| {
                (0..3).map(|k| (points[j][k] - origin[k]) * axis[k]).sum::<f32>() / 2.
            };
            (project(u), -project(v))
        })
    }

    fn face_order() -> [[usize; 4]; 6] {
        // MLOD stores the inverse winding from the native collision faces.
        let outward = [
            [0, 1, 2, 3],
            [4, 7, 6, 5],
            [0, 4, 5, 1],
            [1, 5, 6, 2],
            [2, 6, 7, 3],
            [3, 7, 4, 0],
        ];
        outward.map(|mut face| {
            face.reverse();
            face
        })
    }

    fn verify_convex(&self) -> Result<()> {
        for face in Self::face_order() {
            let [a, b, c, fourth] = face.map(|i| self.vertices[i]);
            let (x, y, z) = normalized(a, b, c)?;
            let height = |p: Coord| x * (p[0] - a[0]) + y * (p[1] - a[1]) + z * (p[2] - a[2]);
            ensure!(
                height(fourth).abs() <= 1e-5 && self.vertices.iter().all(|&p| height(p) >= -1e-5),
                "The moving collision slab is not a planar convex solid"
            );
        }
        Ok(())
    }

    fn component(lod: &LOD) -> Result<String> {
        let largest = lod
            .selections()
            .into_iter()
            .filter_map(|name| {
                name.to_ascii_lowercase()
                    .strip_prefix("component")?
                    .parse::<u32>()
                    .ok()
            })
            .max()
            .context("Source collision LOD has no existing components")?;
        Ok(format!("component{:02}", largest + 1))
    }

    fn selection(&self, base_faces: &[Face], base_points: usize, visible: bool, leaf_points: usize, leaf_faces: usize) -> Result<Vec<u8>> {
        let mut points = vec![0; base_points];
        let mut faces = vec![0; base_faces.len()];
        let mut used = BTreeSet::new();
        if visible && !self.detail_textures.is_empty() {
            for (i, face) in base_faces.iter().enumerate() {
                if self.detail_textures.contains(&face.texture) {
                    used.insert(face.texture.clone());
                    faces[i] = 1;
                    for vertex in &face.vertices {
                        points[vertex.point_index as usize] = 1;
                    }
                }
            }
            ensure!(used == self.detail_textures, "Missing moving hardware/door panels in visual LOD");
            for (i,face) in base_faces.iter().enumerate() {
                ensure!(faces[i] == 1 || face.vertices.iter().all(|v| points[v.point_index as usize] == 0),
                        "Door detail shares moving vertices with static building");
            }
        }
        Ok([points, vec![1; leaf_points], faces, vec![1; leaf_faces]].concat())
    }

    fn append(&self, lod: &mut LOD) -> Result<()> {
        let visible = lod.resolution < 1_000.;
        let component = (!visible).then(|| Self::component(lod)).transpose()?;
        let (n_points, n_faces) = (lod.points.len(), lod.faces.len());
        let (leaf_points, leaf_faces) = self.leaf_mesh(lod.resolution)?;
        ensure!(
            !lod.selections().contains(&SELECTION),
            "The baseline already has this door"
        );
        ensure!(
            lod.uv_set_count() == 0,
            "The fixture relies on per-face UVs only"
        );
        for tag in &mut lod.taggs {
            if tag.is_selection() {
                ensure!(
                    tag.data.len() == n_points + n_faces,
                    "Original selection has invalid weights"
                );
                tag.data.splice(n_points..n_points, vec![0; leaf_points.len()]);
                tag.data.extend(vec![0; leaf_faces.len()]);
            }
            if tag.name == "#Mass#" {
                ensure!(
                    lod.resolution == GEOMETRY && tag.data.len() == n_points * 4,
                    "Unexpected source vertex mass tag"
                );
                for _ in self.vertices {
                    tag.data.extend_from_slice(&2_f32.to_le_bytes());
                }
            }
        }
        lod.points.extend(leaf_points.iter().copied().map(point));
        for &(order, parent) in &leaf_faces {
            let normal = normalized(
                leaf_points[order[0]],
                leaf_points[order[1]],
                leaf_points[order[2]],
            )?;
            let normal_index = lod.face_normals.len() as u32;
            lod.face_normals.push(normal);
            let mut face = Face::new();
            if visible {
                self.apply_surface(&mut face);
            }
            for (index, uv) in order
                .into_iter()
                .zip(self.face_uvs(&leaf_points, order, parent, visible))
            {
                let mut v = Vertex::new();
                v.point_index = (n_points + index) as u32;
                v.normal_index = normal_index;
                v.uv = uv;
                face.vertices.push(v);
            }
            lod.faces.push(face);
        }
        let weight = self.selection(&lod.faces[..n_faces], n_points, visible, leaf_points.len(), leaf_faces.len())?;
        lod.taggs.push(Tagg::new(1, SELECTION, weight.clone()));
        if let Some(component) = component {
            lod.taggs.push(Tagg::new(1, component, weight));
        }
        Ok(())
    }

    fn install(&self, model: &mut P3D, allow_far_lod: bool) -> Result<()> {
        let lods = model.lods.iter().map(LOD::name).collect::<Vec<_>>();
        let far_lod = allow_far_lod && lods.get(1).is_some_and(|lod| lod == "Resolution 3");
        ensure!(
            lods.first().is_some_and(|lod| lod == "Resolution 1")
                && lods[1 + usize::from(far_lod)..]
                    == ["Geometry", "Roadway", "View Geometry", "Fire Geometry"],
            "Unrecognized baseline LODs"
        );
        for lod in &mut model.lods {
            if lod.resolution == GEOMETRY {
                ensure!(
                    lod.properties()
                        .iter()
                        .any(|(key, value)| key == "class" && value == "house")
                        && lod.taggs.iter().any(|tag| tag.name == "#Mass#"),
                    "The baseline needs a native house class and mass"
                );
            }
            if lod.resolution != ROADWAY {
                self.append(lod)?;
            }
        }
        let mut memory = LOD::new(MEMORY);
        memory.points.extend(self.memory.map(point));
        memory.taggs.extend([
            Tagg::new(1, AXIS, vec![1, 1, 0, 0]),
            Tagg::new(1, SOUND, vec![0, 0, 1, 0]),
            Tagg::new(1, SELECTION, vec![0, 0, 0, 1]),
        ]);
        model.lods.insert(2 + usize::from(far_lod), memory);
        Ok(())
    }

    fn verify(&self, base: &P3D, model: &P3D) -> Result<()> {
        ensure!(
            model.lods.len() == base.lods.len() + 1,
            "Wrong exported LOD count"
        );
        for old in &base.lods {
            let lod = model
                .lods
                .iter()
                .find(|lod| lod.resolution == old.resolution)
                .context("Lost baseline LOD")?;
            let (n_points, n_faces) = (old.points.len(), old.faces.len());
            let changed = old.resolution != ROADWAY;
            let (leaf_points, leaf_faces) = if changed {
                self.leaf_mesh(old.resolution)?
            } else {
                (Vec::new(), Vec::new())
            };
            let (np, nf) = (leaf_points.len(), leaf_faces.len());
            ensure!(
                (lod.points.len(), lod.faces.len())
                    == (
                        n_points + np,
                        n_faces + nf
                    ),
                "Unrelated baseline geometry changed"
            );
            let new_tags = if !changed {
                0
            } else if lod.resolution < 1_000. {
                1
            } else {
                2
            };
            ensure!(
                lod.taggs.len() == old.taggs.len() + new_tags,
                "Unrelated baseline tags changed"
            );
            ensure!(
                old.points
                    .iter()
                    .zip(&lod.points)
                    .all(|(a, b)| a.coords == b.coords && a.flags == b.flags)
                    && old
                        .faces
                        .iter()
                        .zip(&lod.faces)
                        .all(|(a, b)| same_face(a, b))
                    && lod.face_normals.starts_with(&old.face_normals)
                    && lod.face_normals.len() == old.face_normals.len() + nf,
                "Original building buffers did not survive"
            );
            for (a, b) in old.taggs.iter().zip(&lod.taggs) {
                ensure!(
                    a.name == b.name && a.active == b.active,
                    "Changed original tag header"
                );
                if changed && a.is_selection() {
                    ensure!(
                        a.data.len() == n_points + n_faces
                            && b.data.len() == n_points + np + n_faces + nf
                            && b.data[..n_points] == a.data[..n_points]
                            && b.data[n_points..n_points + np].iter().all(|&w| w == 0)
                            && b.data[n_points + np..n_points + np + n_faces] == a.data[n_points..]
                            && b.data[n_points + np + n_faces..].iter().all(|&w| w == 0),
                        "Original components did not retain their memberships or include moving door geometry"
                    );
                } else if changed && a.name == "#Mass#" {
                    ensure!(
                        a.data.len() == n_points * 4
                            && b.data.starts_with(&a.data)
                            && b.data.len() == a.data.len() + 32
                            && b.data[a.data.len()..].chunks_exact(4)
                                .all(|bytes| bytes == 2_f32.to_le_bytes().as_slice()),
                        "Original mass buffer or moving door mass changed"
                    );
                } else {
                    ensure!(
                        a.data == b.data,
                        "Original properties, edges or Roadway changed"
                    );
                }
            }
            if changed {
                let selection = lod
                    .taggs
                    .iter()
                    .find(|tag| tag.name == SELECTION)
                    .context("Door lost its bone")?;
                let weight = self.selection(&old.faces, n_points, old.resolution < 1_000., np, nf)?;
                ensure!(selection.active == 1 && selection.data == weight, "Wrong exported door membership");
                if [GEOMETRY, VIEW, FIRE].contains(&lod.resolution) {
                    let name = Self::component(old)?;
                    ensure!(
                        lod.taggs
                            .iter()
                            .any(|tag| tag.name == name && tag.active == 1 && tag.data == weight),
                        "Lost dedicated moving collision component"
                    );
                }
                ensure!(
                    lod.points[n_points..]
                        .iter()
                        .map(|p| (p.coords, p.flags))
                        .eq(leaf_points.iter().map(|&p| { let p = point(p); (p.coords, p.flags) })),
                    "Door vertices changed after export"
                );
                let mut edges = BTreeSet::new();
                for (i, (face, &(expected, parent))) in lod.faces[n_faces..].iter().zip(&leaf_faces).enumerate() {
                    let normal_index = old.face_normals.len() + i;
                    let normal = normalized(leaf_points[expected[0]], leaf_points[expected[1]], leaf_points[expected[2]])?;
                    ensure!(
                        lod.face_normals[normal_index] == normal,
                        "Door slab normal changed after export"
                    );
                    let mut expected_face = Face::new();
                    if lod.resolution < 1_000. {
                        self.apply_surface(&mut expected_face);
                    }
                    for (index, uv) in expected.into_iter().zip(self.face_uvs(&leaf_points, expected, parent, lod.resolution < 1_000.)) {
                        let mut vertex = Vertex::new();
                        vertex.point_index = (n_points + index) as u32;
                        vertex.normal_index = normal_index as u32;
                        vertex.uv = uv;
                        expected_face.vertices.push(vertex);
                    }
                    ensure!(same_face(face, &expected_face), "Door slab face changed after export");
                    for (&a, &b) in expected.iter().zip(expected.iter().cycle().skip(1)) {
                        ensure!(edges.insert((a, b)), "Door slab repeats a directed edge");
                    }
                }
                ensure!(
                    edges.iter().all(|&(a, b)| edges.contains(&(b, a))),
                    "Door slab is not closed"
                );
            }
        }
        let memory = model
            .lods
            .iter()
            .find(|lod| lod.resolution == MEMORY)
            .context("Missing door memory")?;
        ensure!(
            memory.faces.is_empty()
                && memory.face_normals.is_empty()
                && memory.taggs.iter().all(|tag| tag.active == 1)
                && memory
                    .taggs
                    .iter()
                    .map(|tag| (tag.name.as_str(), tag.data.as_slice()))
                    .eq([
                        (AXIS, &[1, 1, 0, 0][..]),
                        (SOUND, &[0, 0, 1, 0][..]),
                        (SELECTION, &[0, 0, 0, 1][..])
                    ])
                && memory
                    .points
                    .iter()
                    .map(|p| (p.coords, p.flags))
                    .eq(self.memory.iter().map(|&p| { let p = point(p); (p.coords, p.flags) })),
            "The original hinge, sound and action coordinates did not survive"
        );
        Ok(())
    }
}

fn same_face(a: &Face, b: &Face) -> bool {
    let vertex = |v: &Vertex| (v.point_index, v.normal_index, v.uv);
    a.flags == b.flags
        && a.texture == b.texture
        && a.material == b.material
        && a.vertices
            .iter()
            .map(vertex)
            .eq(b.vertices.iter().map(vertex))
        && a.spare_vertex.as_ref().map(vertex) == b.spare_vertex.as_ref().map(vertex)
}

const MODEL_CFG: &str = r#"
class CfgSkeletons {
    class BerlinPotsdamerDoorSkeleton {
        isDiscrete = 1;
        skeletonInherit = "";
        skeletonBones[] = {"door1", ""};
    };
};
class CfgModels {
    class berlin_debe01yyk0002lsg {
        skeletonName = "BerlinPotsdamerDoorSkeleton";
        sectionsInherit = "";
        sections[] = {};
        class Animations {
            class Door1 {
                type = "rotation";
                source = "door1";
                selection = "door1";
                axis = "door1_axis";
                memory = 1;
                minValue = 0;
                maxValue = 1;
                angle0 = 0;
                angle1 = 1.570796327;
            };
        };
    };
};
"#;

const CONFIG_CPP: &str = r#"
class CfgPatches {
    class Riffy_Berlin_CityModels {
        units[] = {"Land_berlin_debe01yyk0002lsg"};
        weapons[] = {};
        requiredAddons[] = {"DZ_Structures"};
        requiredVersion = 0.1;
    };
};
class CfgVehicles {
    class HouseNoDestruct;
    class Land_berlin_debe01yyk0002lsg : HouseNoDestruct {
        model = "\riffy\berlinfull\models\city\lod2_389_5818\berlin_debe01yyk0002lsg.p3d";
        class Doors {
            class door1 {
                displayName = "Entry door";
                component = "door1";
                soundPos = "door1_action";
                animPeriod = 1;
                initPhase = 0;
                initOpened = 0;
                soundOpen = "doorWoodFrontOpen";
                soundClose = "doorWoodFrontClose";
                soundLocked = "doorWoodFrontRattle";
                soundOpenABit = "doorWoodFrontOpenABit";
            };
        };
        class DamageSystem {
            class GlobalHealth { class Health { hitpoints = 1000; }; };
            class GlobalArmor {
                class Projectile { class Health { damage = 0; }; };
                class Melee { class Health { damage = 0; }; };
                class FragGrenade { class Health { damage = 0; }; };
            };
            class DamageZones {
                class door1 {
                    class Health { hitpoints = 1000; transferToGlobalCoef = 0; };
                    componentNames[] = {"door1"};
                    fatalInjuryCoef = -1;
                    class ArmorType {
                        class Projectile { class Health { damage = 3; }; };
                        class Melee { class Health { damage = 5; }; };
                    };
                };
            };
        };
    };
};
"#;

fn building_record<'a>(document: &'a Value, id: &str) -> Result<&'a Value> {
    let rows = document["buildings"]
        .as_array()
        .context("Missing buildings")?;
    let mut matches = rows.iter().filter(|row| row["cityGmlId"] == id);
    let row = matches.next().context("Building is absent")?;
    ensure!(matches.next().is_none(), "Building is repeated");
    Ok(row)
}

fn verify_inputs(
    id: &str,
    plan: &Value,
    base_sha: &str,
    geometry: &Path,
    manifest: &Path,
) -> Result<()> {
    let geometry = fs::read(geometry)?;
    let manifest = fs::read(manifest)?;
    let geometry_sha = sha(&geometry);
    let manifest_sha = sha(&manifest);
    let geometry: Value = serde_json::from_slice(&geometry)?;
    let manifest: Value = serde_json::from_slice(&manifest)?;
    let source = building_record(&geometry, id)?;
    let export = building_record(&manifest, id)?;
    ensure!(
        plan["baseGeometrySha256"] == geometry_sha
            && plan["modelManifestSha256"] == manifest_sha
            && manifest["format"] == "berlin-city-direct-mlod-1"
            && manifest["sourceGeometrySha256"] == geometry_sha
            && plan["baseMlodSha256"] == base_sha
            && export["sha256"] == base_sha,
        "Building door plan, original MLOD and geometry manifest do not match"
    );
    for field in ["name", "className", "nativeModelPath", "dayzXYZ"] {
        ensure!(
            !source[field].is_null()
                && export[field] == source[field]
                && plan[field] == source[field],
            "Building identity or placement differs: {field}"
        );
    }
    Ok(())
}

fn export(
    base: &[u8],
    plan_raw: &[u8],
    out: &Path,
    sources: Option<(&Path, &Path)>,
    mapped: bool,
) -> Result<()> {
    let plan: Value = serde_json::from_slice(plan_raw)?;
    let base_sha = sha(base);
    let (id, name, tile_name) = if let Some((geometry, manifest)) = sources {
        let (id, name, tile_name) = if mapped {
            let id = plan["id"].as_str().context("Missing mapped building ID")?;
            let name = plan["name"].as_str().context("Missing model name")?;
            let tile = plan["tile"].as_str().context("Missing model tile")?;
            ensure!(name.starts_with("berlin_") && (8..=63).contains(&name.len())
                && name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_'),
                "Invalid mapped model identifier");
            let fields: Vec<&str> = tile.split('_').collect();
            ensure!(fields.len() == 3 && fields[0] == "lod2" && fields[1].len() == 3
                && fields[2].len() == 4 && fields[1..].iter().all(|s| s.bytes().all(|b| b.is_ascii_digit())),
                "Invalid mapped tile");
            (id, name, tile)
        } else {
            (HAUS_HUTH_ID, HAUS_HUTH_NAME, TILE)
        };
        verify_inputs(id, &plan, &base_sha, geometry, manifest)?;
        (id, name, tile_name)
    } else {
        ensure!(
            base_sha == BASE_SHA
                && plan["baseMlodSha256"] == BASE_SHA
                && plan["baseGeometrySha256"] == BASE_GEO_SHA,
            "Original MLOD differs from the verified Potsdamer house"
        );
        ("DEBE01YYK0002LSg", NAME, TILE)
    };
    let door = Door::parse(&plan, id, name, tile_name)?;
    let original = read_mlod(base)?;
    let mut model = read_mlod(base)?;
    door.install(&mut model, sources.is_some())?;
    let mut encoded = Vec::new();
    model.write(&mut encoded).map_err(|err| anyhow!("{err}"))?;
    door.verify(&original, &read_mlod(&encoded)?)?;
    let addon = out.join("addon");
    let tile = addon.join(tile_name);
    fs::create_dir_all(&tile)?;
    fs::write(tile.join(format!("{name}.p3d")), &encoded)?;
    let (model_cfg, vehicle_cfg) = if mapped {
        (
            MODEL_CFG.replace(NAME, name).replace("BerlinPotsdamerDoorSkeleton", &format!("{name}_Skeleton")),
            CONFIG_CPP.replace(NAME, name).replace(TILE, tile_name)
                .replace(": HouseNoDestruct {", ": HouseNoDestruct {\n        scope = 2;")
                .replace("Riffy_Berlin_CityModels", &format!("Riffy_{name}")),
        )
    } else if sources.is_some() {
        (
            MODEL_CFG
                .replace(NAME, name)
                .replace("BerlinPotsdamerDoorSkeleton", "BerlinHausHuthDoorSkeleton"),
            CONFIG_CPP
                .replace(NAME, name)
                .replace("Riffy_Berlin_CityModels", "Riffy_Berlin_HausHuth_Door"),
        )
    } else {
        (MODEL_CFG.to_owned(), CONFIG_CPP.to_owned())
    };
    fs::write(tile.join("model.cfg"), &model_cfg)?;
    fs::write(addon.join("config.cpp"), &vehicle_cfg)?;
    let animated_lods = original
        .lods
        .iter()
        .filter(|lod| lod.resolution != ROADWAY)
        .map(LOD::name)
        .collect::<Vec<_>>();
    let mut proof = json!({
        "root_prefix": "riffy/berlinfull/models/city",
        "native_asset": plan["nativeModelPath"], "source_mlod_sha256": sha(&encoded),
        "base_mlod_sha256": base_sha, "door_plan_sha256": sha(plan_raw),
        "vehicle_config_sha256": sha(vehicle_cfg.as_bytes()), "model_config_sha256": sha(model_cfg.as_bytes()),
        "world_anchor": plan["dayzXYZ"], "animated_lods": animated_lods,
        "memory": [AXIS, SOUND, SELECTION], "roadway_unchanged": true,
        "original_geometry_unchanged": true, "source_only": true, "swept_dimensions": plan["proof"],
    });
    if sources.is_some() {
        proof["base_geometry_sha256"] = plan["baseGeometrySha256"].clone();
        proof["model_manifest_sha256"] = plan["modelManifestSha256"].clone();
    }
    fs::write(
        out.join("door-source-proof.json"),
        serde_json::to_string_pretty(&proof)? + "\n",
    )?;
    println!(
        "Verified closed source door, {} animated LODs and unchanged native source floor",
        animated_lods.len()
    );
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let (base, plan, out, sources, mapped) = match args.as_slice() {
        [base, plan, out] => (base, plan, out, None, false),
        [base, plan, out, option, geometry, manifest] if option == Path::new("--haus-huth") => {
            (base, plan, out, Some((geometry.as_path(), manifest.as_path())), false)
        }
        [base, plan, out, option, geometry, manifest] if option == Path::new("--mapped") => {
            (base, plan, out, Some((geometry.as_path(), manifest.as_path())), true)
        }
        _ => anyhow::bail!("Usage: export_door_source BASE_MLOD DOOR_PLAN_JSON NEW_DIRECTORY [--haus-huth|--mapped SOURCE_GEOMETRY MODEL_MANIFEST]"),
    };
    ensure!(
        !out.exists() && !out.is_symlink(),
        "Use a fresh door source directory"
    );
    let base = fs::read(base)?;
    let plan = fs::read(plan)?;
    let temporary = out.with_extension(format!("door-part-{}", std::process::id()));
    fs::create_dir(&temporary)?;
    let result = export(&base, &plan, &temporary, sources, mapped).and_then(|_| {
        ensure!(
            !out.exists() && !out.is_symlink(),
            "Output appeared during export"
        );
        fs::rename(&temporary, out)?;
        Ok(())
    });
    if result.is_err() {
        let _ = fs::remove_dir_all(temporary);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn readback_rejects_static_selection_leaks_and_changed_door_mass() {
        let door = Door {
            detail_textures: BTreeSet::new(),
            surface: None,
            vertices: [
                [0., 0., 0.], [1., 0., 0.], [1., 0., 1.], [0., 0., 1.],
                [0., 2., 0.], [1., 2., 0.], [1., 2., 1.], [0., 2., 1.],
            ],
            memory: [[0.; 3]; 4],
        };
        let baseline = || {
            let mut lod = LOD::new(GEOMETRY);
            lod.points.extend([[3., 0., 0.], [4., 0., 0.], [3., 1., 0.]].map(point));
            let mut face = Face::new();
            for index in 0..3 {
                let mut v = Vertex::new();
                v.point_index = index;
                face.vertices.push(v);
            }
            lod.faces.push(face);
            lod.taggs.push(Tagg::new(1, "component01", vec![1; 4]));
            lod.taggs.push(Tagg::new(1, "#Mass#", 2_f32.to_le_bytes().repeat(3)));
            let mut p3d = P3D::new(0x101);
            p3d.lods.push(lod);
            p3d
        };
        let base = baseline();
        let mut model = baseline();
        door.append(&mut model.lods[0]).unwrap();
        let mut memory = LOD::new(MEMORY);
        memory.points.extend(door.memory.map(point));
        memory.taggs.extend([
            Tagg::new(1, AXIS, vec![1, 1, 0, 0]),
            Tagg::new(1, SOUND, vec![0, 0, 1, 0]),
            Tagg::new(1, SELECTION, vec![0, 0, 0, 1]),
        ]);
        model.lods.push(memory);
        door.verify(&base, &model).unwrap();
        // Both point and face padding in static selections must remain zero.
        for index in [3, 12] {
            model.lods[0].taggs[0].data[index] = 1;
            let error = door.verify(&base, &model).unwrap_err();
            assert!(error.to_string().contains("memberships"));
            model.lods[0].taggs[0].data[index] = 0;
        }
        let removed = model.lods[0].taggs[0].data.pop().unwrap();
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].taggs[0].data.push(removed);
        model.lods[0].taggs[1].data[12..16].copy_from_slice(&0_f32.to_le_bytes());
        let error = door.verify(&base, &model).unwrap_err();
        assert!(error.to_string().contains("door mass"));
        model.lods[0].taggs[1].data[12..16].copy_from_slice(&2_f32.to_le_bytes());
        door.verify(&base, &model).unwrap();
    }

    #[test]
    fn readback_rejects_changed_door_surface_normals_and_inactive_memory() {
        let native_path = r"riffy\berlinfull\models\city\lod2_391_5820\berlin_debe01yyk00006af_exterior.p3d";
        let (texture, material) = Door::wood_surface(native_path);
        assert_eq!(texture, r"riffy\berlinfull\models\city\lod2_391_5820\berlin_debe01yyk00006af_exterior_finish_wood_co.paa");
        assert_eq!(material, r"riffy\berlinfull\models\city\lod2_391_5820\berlin_debe01yyk00006af_exterior_finish_wood_facade.rvmat");
        let door = Door {
            detail_textures: BTreeSet::new(),
            surface: Some((texture.clone(), material.clone())),
            vertices: [
                [0., 0., 0.], [1., 0., 0.], [1., 0., 1.], [0., 0., 1.],
                [0., 2., 0.], [1., 2., 0.], [1., 2., 1.], [0., 2., 1.],
            ],
            memory: [[0.; 3]; 4],
        };
        let baseline = || {
            let mut p3d = P3D::new(0x101);
            p3d.lods.push(LOD::new(1.));
            p3d
        };
        let base = baseline();
        let mut model = baseline();
        door.append(&mut model.lods[0]).unwrap();
        let mut memory = LOD::new(MEMORY);
        memory.points.extend(door.memory.map(point));
        memory.taggs.extend([
            Tagg::new(1, AXIS, vec![1, 1, 0, 0]),
            Tagg::new(1, SOUND, vec![0, 0, 1, 0]),
            Tagg::new(1, SELECTION, vec![0, 0, 0, 1]),
        ]);
        model.lods.push(memory);
        door.verify(&base, &model).unwrap();
        assert!(model.lods[0].faces.iter().all(|f| f.texture == texture && f.material == material));
        let mut collision = LOD::new(GEOMETRY);
        collision.taggs.push(Tagg::new(1, "component01", vec![]));
        door.append(&mut collision).unwrap();
        assert!(collision.faces.iter().all(|f| f.texture.is_empty() && f.material.is_empty()));
        // Keep the topology identical while corrupting shading, UVs or texture.
        let normal = model.lods[0].face_normals[0];
        model.lods[0].face_normals[0] = (0., 0., 0.);
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].face_normals[0] = normal;
        model.lods[0].faces[0].vertices[0].normal_index = 99;
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].faces[0].vertices[0].normal_index = 0;
        model.lods[0].faces[0].vertices[0].uv = (0.5, 0.5);
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].faces[0].vertices[0].uv = (0., 0.);
        model.lods[0].faces[0].texture.clear();
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].faces[0].texture = texture;
        model.lods[0].faces[0].material.clear();
        assert!(door.verify(&base, &model).is_err());
        model.lods[0].faces[0].material = material;
        model.lods[1].taggs[0].active = 0;
        assert!(door.verify(&base, &model).is_err());
        model.lods[1].taggs[0].active = 1;
        door.verify(&base, &model).unwrap();
    }

    #[test]
    fn mapped_wood_uvs_keep_physical_scale_on_thin_edges_and_both_lods() {
        let mut door = Door {
            detail_textures: BTreeSet::new(),
            surface: Some(Door::wood_surface("pilot.p3d")),
            vertices: [
                [0., 0., 0.], [0.055, 0., 0.], [0.055, 0., 1.266], [0., 0., 1.266],
                [0., 2.1, 0.], [0.055, 2.1, 0.], [0.055, 2.1, 1.266], [0., 2.1, 1.266],
            ],
            memory: [[0.; 3]; 4],
        };
        let mut near = LOD::new(1.);
        let mut far = LOD::new(3.);
        door.append(&mut near).unwrap();
        door.append(&mut far).unwrap();
        assert_eq!((near.points.len(), near.faces.len()), (16, 14));
        assert_eq!((far.points.len(), far.faces.len()), (8, 6));
        for (i, face) in far.faces.iter().enumerate() {
            let uv = |j: usize| face.vertices[j].uv;
            let (u, v) = match i {
                0 => (0.633, -0.0275),
                1 => (0.0275, -0.633),
                2 | 4 => (0.0275, -1.05),
                _ => (0.633, -1.05),
            };
            // Horizontal cap winding differs, but both axes still preserve
            // the physical dimensions. Check all four UV corners.
            for (j, (eu, ev)) in [(0., 0.), (0., v), (u, v), (u, 0.)].into_iter().enumerate() {
                let (au, av) = uv(j);
                assert!((au - eu).abs() < 1e-6 && (av - ev).abs() < 1e-6, "face {i}, corner {j}");
            }
        }
        // The extra near geometry must remain within the 55 mm collision
        // slab. Each panel's shared corners carry identical projected UVs.
        let (points, faces) = door.leaf_mesh(1.).unwrap();
        for p in &points[8..] {
            assert!(p[0] > 0. && p[0] < 0.055);
            assert!(p[1] > 0. && p[1] < 2.1);
            assert!(p[2] > 0. && p[2] < 1.266);
            assert!((p[0] - 0.008).abs() < 1e-6 || (p[0] - 0.047).abs() < 1e-6);
        }
        let mut uv_by_corner = std::collections::BTreeMap::new();
        for (order, parent) in faces {
            for (j, uv) in order.into_iter().zip(door.face_uvs(&points, order, parent, true)) {
                if let Some(old) = uv_by_corner.insert((parent, j), uv) {
                    assert_eq!(old, uv);
                }
            }
        }
        assert_eq!(near.taggs.last().unwrap().data, vec![1; 30]);
        let mut collision = LOD::new(GEOMETRY);
        collision.taggs.push(Tagg::new(1, "component01", vec![]));
        door.append(&mut collision).unwrap();
        assert_eq!(collision.faces[0].vertices[2].uv, (1., 1.));
        assert_eq!((collision.points.len(), collision.faces.len()), (8, 6));
        door.surface = None;
        let mut legacy = LOD::new(1.);
        door.append(&mut legacy).unwrap();
        assert_eq!(legacy.faces[0].vertices[2].uv, (1., 1.));
        assert_eq!((legacy.points.len(), legacy.faces.len()), (8, 6));
    }

    #[test]
    fn winding_forms_a_convex_slab_and_rejects_a_moved_corner() {
        let mut door = Door {
            detail_textures: BTreeSet::new(),
            surface: None,
            vertices: [
                [0., 0., 0.],
                [1., 0., 0.],
                [1., 0., 1.],
                [0., 0., 1.],
                [0., 2., 0.],
                [1., 2., 0.],
                [1., 2., 1.],
                [0., 2., 1.],
            ],
            memory: [[0.; 3]; 4],
        };
        door.verify_convex().unwrap();
        door.vertices[6][1] = 2.2;
        assert!(door.verify_convex().is_err());
    }
}
