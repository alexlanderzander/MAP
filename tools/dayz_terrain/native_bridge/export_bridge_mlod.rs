//! Write source MLOD for a georeferenced original bridge mesh without Blender.

use anyhow::{Context, Result, ensure};
use dayzmake_core::p3d::{Face, LOD, P3D, Point, Tagg, Vertex};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    env,
    fs::{self, File},
    path::PathBuf,
};

const GEOMETRY: f32 = 1e13;
const ROADWAY: f32 = 3e15;
const ROAD_TEXTURE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
const MIN_UPWARD_NORMAL: f32 = 0.01;
const PROPERTIES: [(&str, &str); 5] = [
    ("class", "road"),
    ("map", "road"),
    ("autocenter", "0"),
    ("damage", "no"),
    ("canocclude", "0"),
];

type Vec3 = [f32; 3];
type Plane = (Vec3, Vec3);

fn sub(a: Vec3, b: Vec3) -> Vec3 {
    std::array::from_fn(|i| a[i] - b[i])
}
fn dot(a: Vec3, b: Vec3) -> f32 {
    (0..3).map(|i| a[i] * b[i]).sum()
}
fn cross(a: Vec3, b: Vec3) -> Vec3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn triplet(value: &Value) -> Result<[f64; 3]> {
    let values = value.as_array().context("Expected coordinate triplet")?;
    ensure!(values.len() == 3, "Expected coordinate triplet");
    let mut point = [0.; 3];
    for (out, input) in point.iter_mut().zip(values) {
        *out = input
            .as_f64()
            .filter(|v| v.is_finite())
            .context("Nonfinite coordinate")?;
    }
    Ok(point)
}

struct Mesh {
    points: Vec<Vec3>,
    faces: Vec<Vec<usize>>,
}

impl Mesh {
    fn read(value: &Value) -> Result<Self> {
        let points = value["vertices"]
            .as_array()
            .context("Mesh has no vertices")?
            .iter()
            .map(|v| {
                let [east, north, up] = triplet(v)?;
                ensure!(
                    [east, north, up].into_iter().all(|n| n.abs() < 200.),
                    "Bridge mesh requires local metre coordinates"
                );
                Ok([east as f32, up as f32, north as f32])
            })
            .collect::<Result<Vec<_>>>()?;
        let faces = value["faces"]
            .as_array()
            .context("Mesh has no faces")?
            .iter()
            .map(|value| {
                let face = value.as_array().context("Invalid bridge face")?;
                ensure!(
                    (3..=4).contains(&face.len()),
                    "Bridge faces need three or four vertices"
                );
                let ids = face
                    .iter()
                    .rev()
                    .map(|v| {
                        v.as_u64()
                            .map(|i| i as usize)
                            .filter(|&i| i < points.len())
                            .context("Bridge face index outside its mesh")
                    })
                    .collect::<Result<Vec<_>>>()?;
                ensure!(
                    (0..ids.len()).all(|i| !ids[..i].contains(&ids[i])),
                    "Bridge face repeats a vertex"
                );
                Ok(ids)
            })
            .collect::<Result<Vec<_>>>()?;
        ensure!(points.len() >= 3 && !faces.is_empty(), "Empty bridge mesh");
        Ok(Self { points, faces })
    }

    fn plane(&self, face: &[usize]) -> Result<Plane> {
        let (a, b, c) = (
            self.points[face[0]],
            self.points[face[1]],
            self.points[face[2]],
        );
        let normal = cross(sub(b, a), sub(c, a));
        let length = dot(normal, normal).sqrt();
        ensure!(length > 1e-4, "Bridge geometry has a degenerate face");
        let unit = normal.map(|v| v / length);
        ensure!(
            face.iter()
                .all(|&i| dot(unit, sub(self.points[i], a)).abs() <= 1e-4),
            "Bridge face is not planar"
        );
        Ok((a, unit))
    }

    fn closed_convex(&self) -> Result<Vec<Plane>> {
        let mut directed = BTreeMap::new();
        let mut planes = Vec::new();
        for face in &self.faces {
            let plane = self.plane(face)?;
            ensure!(
                self.points
                    .iter()
                    .all(|&p| dot(plane.1, sub(p, plane.0)) <= 1e-4),
                "Collision part is nonconvex or inward-facing"
            );
            for (&a, &b) in face.iter().zip(face.iter().cycle().skip(1)) {
                ensure!(
                    directed.insert((a, b), ()).is_none(),
                    "Repeated collision edge"
                );
            }
            planes.push(plane);
        }
        ensure!(
            self.points.len() >= 4
                && directed
                    .keys()
                    .all(|&(a, b)| directed.contains_key(&(b, a))),
            "Collision part is not closed"
        );
        Ok(planes)
    }

    fn append(&self, lod: &mut LOD, textures: &[&str]) -> Result<()> {
        ensure!(
            textures.len() == self.faces.len(),
            "Expected one texture per bridge face"
        );
        let offset = lod.points.len() as u32;
        lod.points.extend(self.points.iter().map(|p| {
            let mut output = Point::new();
            output.coords = (p[0], p[1], p[2]);
            output
        }));
        for (face, texture) in self.faces.iter().zip(textures) {
            let (_, normal) = self.plane(face)?;
            let normal_index = lod.face_normals.len() as u32;
            // MLOD source winding is the inverse of native ODOL winding. This matches the
            // source/compiled Monbijou roadway and preserves upward faces after Binarize.
            lod.face_normals.push((-normal[0], -normal[1], -normal[2]));
            let mut output = Face::new();
            output.texture = (*texture).to_owned();
            for (&index, uv) in face
                .iter()
                .rev()
                .zip([(0., 0.), (0., 1.), (1., 1.), (1., 0.)])
            {
                let mut vertex = Vertex::new();
                vertex.point_index = offset + index as u32;
                vertex.normal_index = normal_index;
                vertex.uv = uv;
                output.vertices.push(vertex);
            }
            lod.faces.push(output);
        }
        Ok(())
    }
}

fn property(name: &str, value: &str) -> Tagg {
    let mut payload = vec![0; 128];
    payload[..name.len()].copy_from_slice(name.as_bytes());
    payload[64..64 + value.len()].copy_from_slice(value.as_bytes());
    Tagg::new(1, "#Property#", payload)
}

fn collision_lod(resolution: f32, meshes: &[Mesh], structure_only: bool) -> Result<LOD> {
    let mut lod = LOD::new(resolution);
    for mesh in meshes {
        mesh.append(&mut lod, &vec![""; mesh.faces.len()])?;
    }
    let (mut vertex_offset, mut face_offset) = (0, lod.points.len());
    for (i, mesh) in meshes.iter().enumerate() {
        let mut selected = vec![0; lod.points.len() + lod.faces.len()];
        selected[vertex_offset..vertex_offset + mesh.points.len()].fill(1);
        selected[face_offset..face_offset + mesh.faces.len()].fill(1);
        lod.taggs
            .push(Tagg::new(1, format!("component{:02}", i + 1), selected));
        vertex_offset += mesh.points.len();
        face_offset += mesh.faces.len();
    }
    if resolution == GEOMETRY {
        // Every component is a static collision solid. Its mass is needed by Binarize.
        lod.taggs.push(Tagg::new(
            1,
            "#Mass#",
            vec![(1000. / lod.points.len() as f32).to_le_bytes(); lod.points.len()].concat(),
        ));
        lod.taggs.extend(
            PROPERTIES
                .into_iter()
                .filter(|(key, _)| !structure_only || !matches!(*key, "class" | "map"))
                .map(|(key, value)| property(key, value)),
        );
    }
    Ok(lod)
}

fn structural_overlap_area(vertices: &[Vec3], planes: &[Plane]) -> f32 {
    // A roadway lying on an upper supporting plane never enters this convex solid.
    // Require exact contact in the exported coordinates to keep penetrations testable.
    if planes.iter().any(|&(anchor, normal)| {
        normal[1] > MIN_UPWARD_NORMAL
            && vertices
                .iter()
                .all(|&point| dot(normal, sub(point, anchor)) == 0.)
    }) {
        return 0.;
    }
    let mut polygon = vertices.to_vec();
    for &(anchor, normal) in planes {
        let Some(&last) = polygon.last() else {
            return 0.;
        };
        let mut previous = last;
        let mut prior = dot(normal, sub(previous, anchor));
        let mut clipped = Vec::new();
        for &point in &polygon {
            let distance = dot(normal, sub(point, anchor));
            if (prior <= 0.) != (distance <= 0.) {
                let t = prior / (prior - distance);
                clipped.push(std::array::from_fn(|i| {
                    previous[i] + t * (point[i] - previous[i])
                }));
            }
            if distance <= 0. {
                clipped.push(point);
            }
            previous = point;
            prior = distance;
        }
        polygon = clipped;
    }
    let Some(&a) = polygon.first() else {
        return 0.;
    };
    polygon[1..]
        .windows(2)
        .map(|p| {
            let v = cross(sub(p[0], a), sub(p[1], a));
            dot(v, v).sqrt() * 0.5
        })
        .sum()
}

fn build_mesh(source: &Value, structure_only: bool) -> Result<P3D> {
    let visual = Mesh::read(&source["visual"])?;
    let colors = source["visual"]["material"]
        .as_array()
        .context("Missing bridge materials")?
        .iter()
        .map(|value| {
            let color = match value.as_str() {
                Some("deck") => "#(argb,8,8,3)color(0.31,0.31,0.30,1,CO)",
                Some("rail") => "#(argb,8,8,3)color(0.28,0.29,0.30,1,CO)",
                Some("stone") => "#(argb,8,8,3)color(0.50,0.47,0.40,1,CO)",
                _ => anyhow::bail!("Unsupported bridge surface material"),
            };
            Ok(color)
        })
        .collect::<Result<Vec<_>>>()?;
    let solids = source["colliders"]
        .as_array()
        .context("Missing bridge collision solids")?
        .iter()
        .map(Mesh::read)
        .collect::<Result<Vec<_>>>()?;
    ensure!(!solids.is_empty(), "Bridge requires collision geometry");
    let bounds = solids
        .iter()
        .map(Mesh::closed_convex)
        .collect::<Result<Vec<_>>>()?;
    let mut resolution = LOD::new(1.);
    visual.append(&mut resolution, &colors)?;
    let mut model = P3D::new(0x101);
    model.lods.extend([
        resolution,
        collision_lod(GEOMETRY, &solids, structure_only)?,
    ]);
    if !structure_only {
        let deck = Mesh::read(&source["roadway"])?;
        for face in &deck.faces {
            ensure!(
                deck.plane(face)?.1[1] > MIN_UPWARD_NORMAL,
                "Roadway face must point upwards"
            );
            let boundary = face.iter().map(|&i| deck.points[i]).collect::<Vec<_>>();
            ensure!(
                bounds
                    .iter()
                    .all(|planes| structural_overlap_area(&boundary, planes) <= 0.001),
                "Roadway overlaps structural collision"
            );
        }
        let mut roadway = LOD::new(ROADWAY);
        deck.append(&mut roadway, &vec![ROAD_TEXTURE; deck.faces.len()])?;
        model.lods.push(roadway);
    }
    model.lods.extend([
        collision_lod(6e15, &solids, structure_only)?,
        collision_lod(7e15, &solids, structure_only)?,
    ]);
    Ok(model)
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let (source, out, structure_only) = match args.as_slice() {
        [source, out] => (source, out, false),
        [flag, source, out] if flag.as_os_str() == "--structure-only" => (source, out, true),
        _ => anyhow::bail!(
            "Usage: export_bridge_mlod [--structure-only] GEOMETRY_JSON NEW_BRIDGE_DIRECTORY"
        ),
    };
    let input: Value = serde_json::from_slice(&fs::read(source)?)?;
    let name = input["name"]
        .as_str()
        .filter(|n| {
            n.starts_with("berlin_")
                && n.bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
        })
        .context("Invalid bridge name")?;
    let [e, n, y] = triplet(&input["originUtm"])?;
    let (x, z) = (e - 368_000., n - 5_796_000.);
    ensure!(
        (0. ..49_152.).contains(&x) && (0. ..49_152.).contains(&z),
        "Bridge origin outside BerlinFull"
    );
    let model = build_mesh(&input, structure_only)?;
    fs::create_dir(out)?;
    fs::create_dir(out.join("models"))?;
    let model_name = format!("{name}.p3d");
    let path = out.join("models").join(&model_name);
    model
        .write(&mut File::create(&path)?)
        .map_err(|e| anyhow::anyhow!("{e}"))?;
    let reread = P3D::read(&mut File::open(&path)?).map_err(|e| anyhow::anyhow!("{e}"))?;
    let lods = reread.lods.iter().map(LOD::name).collect::<Vec<_>>();
    ensure!(
        lods == model.lods.iter().map(LOD::name).collect::<Vec<_>>(),
        "Bridge MLOD readback LODs differ"
    );
    for (saved, original) in reread.lods.iter().zip(&model.lods) {
        ensure!(
            saved.selections() == original.selections()
                && saved
                    .points
                    .iter()
                    .map(|p| p.coords)
                    .eq(original.points.iter().map(|p| p.coords))
                && saved.faces.len() == original.faces.len()
                && saved.faces.iter().zip(&original.faces).all(|(a, b)| {
                    a.texture == b.texture
                        && a.vertices
                            .iter()
                            .map(|v| v.point_index)
                            .eq(b.vertices.iter().map(|v| v.point_index))
                }),
            "Bridge MLOD source geometry readback differs"
        );
    }
    if let Some(roadway) = reread.lods.iter().find(|lod| lod.name() == "Roadway") {
        ensure!(
            roadway.faces.iter().all(|face| {
                let point = |index: usize| {
                    let (x, y, z) =
                        roadway.points[face.vertices[index].point_index as usize].coords;
                    [x, y, z]
                };
                let a = point(0);
                let winding = cross(sub(point(1), a), sub(point(2), a))[1];
                face.texture == ROAD_TEXTURE
                    && winding < 0.
                    && face
                        .vertices
                        .iter()
                        .all(|v| roadway.face_normals[v.normal_index as usize].1 < 0.)
            }),
            "Bridge MLOD roadway texture or source winding differs after readback"
        );
    }
    let model_path = format!(r"riffy\berlinfull\models\bridge\{model_name}");
    fs::write(
        out.join("template-names.csv"),
        format!("template,work_drive_model\n{name},P:\\{model_path}\n"),
    )?;
    fs::write(
        out.join("terrain-builder-bridge.txt"),
        format!("\"{name}\";{:.3};{z:.3};0;0;0;1;{y:.3}\n", 200_000. + x),
    )?;
    let proof = json!({"world":"berlinfull","name":name,"originUtm":[e,n,y],"crs":"EPSG:25833",
        "bbox":[368000,5796000,417152,5845152],"terrainBuilderOrigin":[200000,0],"dayzXYZ":[x,y,z],
        "model":format!("models/{model_name}"),"fileSha256":{model_name:format!("{:x}",Sha256::digest(fs::read(path)?))},
        "lods":lods,"roadwayTexture":(!structure_only).then_some(ROAD_TEXTURE),"exactSourceMeshVerified":true,
        "sourceRoadwayWinding":(!structure_only).then_some("negative_y_before_binarize"),
        "collisionComponents":reread.lods[1].selections(),"runtimeAssetPath":model_path});
    fs::write(
        out.join("manifest.json"),
        serde_json::to_string_pretty(&proof)? + "\n",
    )?;
    println!(
        "Verified unbinarized MLOD with {} closed collision solids.",
        reread.lods[1].selections().len()
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roadway_can_touch_the_top_but_cannot_enter_the_slab_or_touch_its_underside() {
        let planes = [
            ([1., 0., 0.], [1., 0., 0.]),
            ([0., 0., 0.], [-1., 0., 0.]),
            ([0., 1., 0.], [0., 1., 0.]),
            ([0., 0., 0.], [0., -1., 0.]),
            ([0., 0., 1.], [0., 0., 1.]),
            ([0., 0., 0.], [0., 0., -1.]),
        ];
        let deck = |height| {
            [
                [0.25, height, 0.25],
                [0.25, height, 0.75],
                [0.75, height, 0.75],
                [0.75, height, 0.25],
            ]
        };
        assert_eq!(structural_overlap_area(&deck(1.), &planes), 0.);
        assert_eq!(
            structural_overlap_area(&deck(1. - f32::EPSILON), &planes),
            0.25
        );
        assert_eq!(structural_overlap_area(&deck(0.), &planes), 0.25);

        let raised_end = [
            [0.25, 1.1, 0.25],
            [0.25, 1.1, 0.75],
            [0.75, 0.9, 0.75],
            [0.75, 0.9, 0.25],
        ];
        assert!(structural_overlap_area(&raised_end, &planes) > 0.1);
    }
}
