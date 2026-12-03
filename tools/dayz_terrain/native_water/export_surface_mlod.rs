//! Write and independently reread stock-pattern MLOD sources for clipped Berlin water.

use anyhow::{anyhow, ensure, Context, Result};
use dayzmake_core::p3d::{Face, Point, Tagg, Vertex, LOD, P3D};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    env,
    fs::{self, File},
    path::{Path, PathBuf},
};

const GEOMETRY: f32 = 1e13;
const MEMORY: f32 = 1e15;
const ROADWAY: f32 = 3e15;
const ROADWAY_TEXTURE: &str = r"dz\surfaces\data\roadway\water_ext.paa";
const WATER_NORMAL: &str = r"dz\data\data\normalmap1_dxt5.paa";
const WATER_MATERIAL: &str = r"dz\water\ponds\data\water_lake.rvmat";
const ORIGIN: [f64; 2] = [368_000., 5_796_000.];
const WORLD_SIZE: f32 = 49_152.;

fn array<const N: usize>(value: &Value) -> Result<[f64; N]> {
    let rows = value.as_array().context("Coordinate must be an array")?;
    ensure!(rows.len() == N, "Wrong coordinate dimensions");
    let mut result = [0.; N];
    for (out, number) in result.iter_mut().zip(rows) {
        *out = number
            .as_f64()
            .filter(|n| n.is_finite())
            .context("Nonfinite coordinate")?;
    }
    Ok(result)
}

fn name(value: &Value, key: &str) -> Result<String> {
    value[key]
        .as_str()
        .filter(|value| {
            (1..=64).contains(&value.len())
                && value
                    .bytes()
                    .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_')
        })
        .map(str::to_owned)
        .with_context(|| format!("Invalid identifier {key}"))
}

fn point(x: f32, z: f32) -> Point {
    let mut result = Point::new();
    result.coords = (x, 0., z);
    result
}

fn property(name: &str, value: &str) -> Tagg {
    let mut payload = vec![0; 128];
    payload[..name.len()].copy_from_slice(name.as_bytes());
    payload[64..64 + value.len()].copy_from_slice(value.as_bytes());
    Tagg::new(1, "#Property#", payload)
}

fn cross([a, b, c]: [[f32; 2]; 3]) -> f64 {
    let [a, b, c] = [a, b, c].map(|point| point.map(f64::from));
    (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
}

struct Surface {
    origin: [f32; 2],
    points: Vec<[f32; 2]>,
    faces: Vec<[usize; 3]>,
}

impl Surface {
    fn read(value: &Value, anchor: [f64; 3]) -> Result<Self> {
        let absolute = array::<2>(&value["origin"])?;
        let origin = [absolute[0] - ORIGIN[0], absolute[1] - ORIGIN[1]];
        ensure!(
            origin == [anchor[0], anchor[2]] && value["stageM"].as_f64() == Some(anchor[1]),
            "Placement differs from its surveyed surface"
        );
        let origin = origin.map(|c| c as f32);
        ensure!(
            origin.into_iter().all(|c| (0. ..=WORLD_SIZE).contains(&c)),
            "Invalid model origin"
        );
        let points = value["points"]
            .as_array()
            .context("Missing native surface coordinates")?
            .iter()
            .map(|value| {
                let local = array::<2>(value)?;
                ensure!(
                    local
                        .iter()
                        .all(|n| n.abs() <= 96. && (n * 256.).fract() == 0.),
                    "Unsnapped or mis-scaled local water point"
                );
                let local = local.map(|n| n as f32);
                ensure!(
                    local
                        .iter()
                        .zip(origin)
                        .all(|(&c, zero)| (0. ..=WORLD_SIZE).contains(&(c + zero))),
                    "Water point outside Berlin"
                );
                Ok(local)
            })
            .collect::<Result<Vec<_>>>()?;
        ensure!(
            (3..=u16::MAX as usize).contains(&points.len()),
            "Invalid native point count"
        );
        let mut unique = BTreeSet::new();
        let faces = value["triangles"]
            .as_array()
            .context("Missing native surface faces")?
            .iter()
            .map(|face| {
                let fields = face.as_array().context("Face must be an array")?;
                ensure!(fields.len() == 3, "Water uses triangles");
                let mut indices = [0; 3];
                for (out, item) in indices.iter_mut().zip(fields) {
                    *out = item
                        .as_u64()
                        .and_then(|i| usize::try_from(i).ok())
                        .filter(|&i| i < points.len())
                        .context("Invalid water face index")?;
                }
                ensure!(
                    cross(indices.map(|i| points[i])) > 0.
                        && unique.insert({
                            let mut sorted = indices;
                            sorted.sort_unstable();
                            sorted
                        }),
                    "Water face is degenerate, duplicated or wound incorrectly"
                );
                Ok(indices)
            })
            .collect::<Result<Vec<_>>>()?;
        ensure!(
            (1..=u16::MAX as usize).contains(&faces.len()),
            "Invalid native face count"
        );
        Ok(Self {
            origin,
            points,
            faces,
        })
    }

    fn lod(&self, resolution: f32, texture: &str, material: &str) -> LOD {
        let mut lod = LOD::new(resolution);
        lod.points
            .extend(self.points.iter().map(|&[x, z]| point(x, z)));
        // MLOD endianness and coordinate winding match the verified bridge export.
        // Binarize reverses source winding into the engine's upward Roadway normals.
        lod.face_normals.push((0., -1., 0.));
        for indices in &self.faces {
            let mut face = Face::new();
            face.texture = texture.to_owned();
            face.material = material.to_owned();
            for &index in indices {
                let [x, z] = self.points[index];
                let mut vertex = Vertex::new();
                vertex.point_index = index as u32;
                vertex.uv = ((self.origin[0] + x) / 52., (self.origin[1] + z) / 52.);
                face.vertices.push(vertex);
            }
            lod.faces.push(face);
        }
        lod
    }

    fn corners(&self) -> [[f32; 2]; 4] {
        let (mut min, mut max) = (self.points[0], self.points[0]);
        for [x, z] in &self.points {
            min = [min[0].min(*x), min[1].min(*z)];
            max = [max[0].max(*x), max[1].max(*z)];
        }
        [min, [min[0], max[1]], max, [max[0], min[1]]]
    }

    fn mlod(&self) -> P3D {
        let mut render = self.lod(1., WATER_NORMAL, WATER_MATERIAL);
        render.taggs.push(property("lodnoshadow", "1"));
        let mut geometry = LOD::new(GEOMETRY);
        geometry.taggs.extend([
            property("damage", "no"),
            property("class", "pond"),
            property("autocenter", "0"),
        ]);
        let mut memory = LOD::new(MEMORY);
        memory
            .points
            .extend(self.corners().map(|[x, z]| point(x, z)));
        let roadway = self.lod(ROADWAY, ROADWAY_TEXTURE, "");
        let mut model = P3D::new(0x101);
        model.lods.extend([render, geometry, memory, roadway]);
        model
    }

    fn verify(&self, model: &P3D) -> Result<()> {
        ensure!(
            model.lods.iter().map(LOD::name).collect::<Vec<_>>()
                == ["Resolution 1", "Geometry", "Memory", "Roadway"],
            "The water source lost a native LOD"
        );
        for (index, texture, material) in
            [(0, WATER_NORMAL, WATER_MATERIAL), (3, ROADWAY_TEXTURE, "")]
        {
            let lod = &model.lods[index];
            ensure!(
                lod.points
                    .iter()
                    .map(|point| point.coords)
                    .eq(self.points.iter().map(|&[x, z]| (x, 0., z)))
                    && lod.face_normals == [(0., -1., 0.)]
                    && lod.faces.len() == self.faces.len(),
                "Water LOD geometry differs after MLOD readback"
            );
            for (face, indices) in lod.faces.iter().zip(&self.faces) {
                ensure!(
                    face.texture == texture
                        && face.material == material
                        && face
                            .vertices
                            .iter()
                            .map(|v| v.point_index as usize)
                            .eq(indices.iter().copied())
                        && face.vertices.iter().all(|v| v.normal_index == 0),
                    "Water face data differs after MLOD readback"
                );
            }
        }
        ensure!(
            model.lods[1].points.is_empty()
                && model.lods[1].faces.is_empty()
                && model.lods[1]
                    .properties()
                    .iter()
                    .any(|(key, value)| key == "class" && value == "pond")
                && model.lods[2]
                    .points
                    .iter()
                    .map(|point| point.coords)
                    .eq(self.corners().into_iter().map(|[x, z]| (x, 0., z)))
                && model.lods[2].faces.is_empty(),
            "Expected the stock pond's empty collision Geometry and four Memory points"
        );
        Ok(())
    }
}

fn file_hash(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn export(source: &Path, output: &Path) -> Result<()> {
    let raw = fs::read(source.join("surface-manifest.json"))?;
    let manifest: Value = serde_json::from_slice(&raw)?;
    ensure!(
        manifest["version"] == 1
            && manifest["world"] == "berlinfull"
            && manifest["nativeStatus"] == "source_fixture_only"
            && manifest["terrainBedWritten"] == false
            && array::<2>(&manifest["originUtm"])? == ORIGIN,
        "Invalid source water manifest"
    );
    let reach = name(&manifest, "reachName")?;
    let model_root = output.join("models");
    fs::create_dir(&model_root)?;
    let tiles = manifest["tiles"]
        .as_array()
        .context("Missing source water meshes")?;
    ensure!(!tiles.is_empty(), "Empty source water catalogue");
    let mut seen = BTreeSet::new();
    let mut evidence = Vec::new();
    for tile in tiles {
        let id = name(tile, "id")?;
        let expected = format!("meshes/{id}.json");
        let virtual_path = format!("riffy/berlinfull/models/water/{reach}/{id}.p3d");
        ensure!(
            seen.insert(id.clone())
                && tile["meshPath"] == expected
                && tile["model"] == virtual_path,
            "Duplicate or unexpected water asset path"
        );
        let entry = fs::read(source.join(expected))?;
        ensure!(
            tile["meshSha256"] == file_hash(&entry),
            "Changed water mesh {id}"
        );
        let mesh: Value = serde_json::from_slice(&entry)?;
        ensure!(mesh["name"] == id, "Wrong mesh for {id}");
        let surface = Surface::read(&mesh, array::<3>(&tile["dayzXYZ"])?)?;
        let model = surface.mlod();
        let filename = model_root.join(format!("{id}.p3d"));
        model
            .write(&mut File::create_new(&filename)?)
            .map_err(|error| anyhow!("{error}"))?;
        let bytes = fs::read(&filename)?;
        let reread = P3D::read(&mut bytes.as_slice()).map_err(|error| anyhow!("{error}"))?;
        surface.verify(&reread)?;
        evidence.push(json!({"model": virtual_path, "dayzXYZ": tile["dayzXYZ"],
                             "triangles": surface.faces.len(), "sourceMlodSha256": file_hash(&bytes)}));
    }
    let report = json!({
        "world": "berlinfull", "sourceManifestSha256": file_hash(&raw),
        "lods": ["Resolution 1", "Geometry", "Memory", "Roadway"],
        "roadwayTexture": ROADWAY_TEXTURE, "renderTexture": WATER_NORMAL,
        "renderMaterial": WATER_MATERIAL, "geometryClass": "pond",
        "status": "mlod_source_readback_only", "tiles": evidence
    });
    fs::write(
        output.join("mlod-proof.json"),
        serde_json::to_string_pretty(&report)? + "\n",
    )?;
    println!("Verified {} editable water source models", tiles.len());
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let [source, out] = args.as_slice() else {
        anyhow::bail!("Usage: export_surface_mlod SURFACE_SOURCE NEW_OUTPUT_DIRECTORY");
    };
    ensure!(!out.exists() && !out.is_symlink(), "Output already exists");
    let temporary = out.with_extension(format!("water-part-{}", std::process::id()));
    fs::create_dir(&temporary)?;
    let result = export(source, &temporary).and_then(|_| {
        ensure!(!out.exists() && !out.is_symlink(), "Output already exists");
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

    fn fixture() -> Value {
        json!({"origin": [368010., 5796010.], "stageM": 30.791,
               "points": [[0.,0.], [2.,0.], [0.,2.]], "triangles": [[0,1,2]]})
    }

    #[test]
    fn readback_preserves_the_stock_water_lods() {
        let surface = Surface::read(&fixture(), [10., 30.791, 10.]).unwrap();
        let mut bytes = Vec::new();
        surface.mlod().write(&mut bytes).unwrap();
        surface
            .verify(&P3D::read(&mut bytes.as_slice()).unwrap())
            .unwrap();
    }

    #[test]
    fn inverted_or_misplaced_faces_fail() {
        let mut mesh = fixture();
        mesh["triangles"] = json!([[2, 1, 0]]);
        assert!(Surface::read(&mesh, [10., 30.791, 10.]).is_err());
        assert!(Surface::read(&fixture(), [11., 30.791, 10.]).is_err());
    }
}
