//! Verify the native compiler receipts and unchanged pond geometry of a water model batch.

use anyhow::{ensure, Context, Result};
use dayzmake_core::{
    odol::Odol,
    p3d::{LOD, P3D},
};
use dz_core::model_info::parse_odol_header;
use forest_core::odol;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    env, fs,
    io::{self, Cursor, Write},
    path::{Path, PathBuf},
};

const GEOMETRY: f32 = 1e13;
const MEMORY: f32 = 1e15;
const ROADWAY: f32 = 3e15;
const RESOLUTIONS: [f32; 4] = [1., GEOMETRY, MEMORY, ROADWAY];
const ROADWAY_TEXTURE: &str = "dz/surfaces/data/roadway/water_ext.paa";
const RENDER_TEXTURE: &str = "dz/data/data/normalmap1_dxt5.paa";
const RENDER_MATERIAL: &str = "dz/water/ponds/data/water_lake.rvmat";

type Point = [f32; 3];
type PointKey = [u32; 3];
type FaceKey = [PointKey; 3];

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn file(path: &Path) -> Result<Vec<u8>> {
    ensure!(
        fs::symlink_metadata(path)?.is_file() && fs::canonicalize(path)? == path,
        "Expected a physical compiler file: {}",
        path.display()
    );
    fs::read(path).with_context(|| format!("Reading {}", path.display()))
}

fn path_key(value: &str) -> String {
    value
        .split(['\\', '/'])
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join("/")
        .to_ascii_lowercase()
}

fn name(value: &Value) -> Result<&str> {
    value
        .as_str()
        .filter(|value| {
            (1..=64).contains(&value.len())
                && value
                    .bytes()
                    .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_')
        })
        .context("Invalid water model identifier")
}

fn path_value(value: &Value) -> String {
    path_key(value.as_str().unwrap_or_default())
}

fn key(point: Point) -> Result<PointKey> {
    ensure!(
        point.iter().all(|v| v.is_finite() && v.abs() <= 96.) && point[1] == 0.,
        "Water point is nonflat, nonfinite or too far from the model origin"
    );
    Ok(point.map(|v| if v == 0. { 0 } else { v.to_bits() }))
}

fn directed_face(mut coordinates: [Point; 3], native: bool) -> Result<FaceKey> {
    let [a, b, c] = coordinates.map(|point| point.map(f64::from));
    let normal_y = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]);
    ensure!(
        if native { normal_y > 0. } else { normal_y < 0. },
        "Water face is degenerate or has the wrong winding"
    );
    // Binarize reverses the editable downward winding to the native upward one.
    if native {
        coordinates.reverse();
    }
    let mut keys = [
        key(coordinates[0])?,
        key(coordinates[1])?,
        key(coordinates[2])?,
    ];
    let first = keys
        .iter()
        .enumerate()
        .min_by_key(|(_, value)| *value)
        .unwrap()
        .0;
    keys.rotate_left(first);
    Ok(keys)
}

fn source_faces(lod: &LOD, texture: &str, material: &str) -> Result<Vec<FaceKey>> {
    lod.faces
        .iter()
        .map(|face| {
            ensure!(
                face.vertices.len() == 3
                    && path_key(&face.texture) == texture
                    && path_key(&face.material) == material,
                "Water source triangle or face resources differ"
            );
            let mut points = [[0.; 3]; 3];
            for (out, vertex) in points.iter_mut().zip(&face.vertices) {
                let (x, y, z) = lod
                    .points
                    .get(vertex.point_index as usize)
                    .context("Invalid source water vertex index")?
                    .coords;
                *out = [x, y, z];
            }
            directed_face(points, false)
        })
        .collect()
}

fn native_faces(lod: &odol::Lod, texture: &str, material: &str) -> Result<Vec<FaceKey>> {
    ensure!(
        lod.faces.len() == lod.face_textures.len() && lod.faces.len() == lod.face_materials.len(),
        "Native water face resource arrays differ"
    );
    lod.faces
        .iter()
        .zip(&lod.face_textures)
        .zip(&lod.face_materials)
        .map(|((face, &texture_id), &material_id)| {
            let texture_name = lod
                .textures
                .get(usize::from(texture_id))
                .context("Native water face lost its texture")?;
            let material_name = if material_id == -1 {
                ""
            } else {
                &lod.materials
                    .get(usize::try_from(material_id)?)
                    .context("Native water face lost its material")?
                    .name
            };
            ensure!(
                face.len() == 3
                    && path_key(texture_name) == texture
                    && path_key(material_name) == material,
                "Native water triangle or face resources differ"
            );
            let mut points = [[0.; 3]; 3];
            for (out, &index) in points.iter_mut().zip(face) {
                *out = *lod
                    .vertices
                    .get(usize::from(index))
                    .context("Invalid native water vertex index")?;
            }
            directed_face(points, true)
        })
        .collect()
}

fn compare_faces(
    source: &LOD,
    native: &odol::Lod,
    triangles: usize,
    texture: &str,
    material: &str,
) -> Result<()> {
    let mut before = source_faces(source, texture, material)?;
    let mut after = native_faces(native, texture, material)?;
    ensure!(
        triangles > 0 && before.len() == triangles && after.len() == triangles,
        "Water face count differs ({} source / {} native / {triangles} surveyed)",
        before.len(),
        after.len()
    );
    before.sort_unstable();
    after.sort_unstable();
    ensure!(
        before == after,
        "Directed water triangles differ after winding normalization"
    );
    Ok(())
}

fn verify_model(source: &P3D, bytes: &[u8], triangles: usize) -> Result<()> {
    let properties = Odol::read(&mut Cursor::new(bytes))?;
    let model_info = parse_odol_header(bytes).context("Missing native water model center")?;
    ensure!(
        properties.version == 56
            && properties.property_class == "pond"
            && properties.mass == 0.
            && model_info.center == [0.; 3],
        "Expected an ODOL v56 pond with zero mass and fixed model center"
    );
    ensure!(
        source.lods.iter().map(|lod| lod.resolution).eq(RESOLUTIONS)
            && properties
                .lods
                .iter()
                .map(|lod| lod.resolution)
                .eq(RESOLUTIONS),
        "Expected Resolution 1, Geometry, Memory and Roadway LODs"
    );
    let source_geometry = &source.lods[1];
    let geometry = &properties.lods[1];
    ensure!(
        source_geometry.points.is_empty()
            && source_geometry.faces.is_empty()
            && geometry.vertex_count == 0
            && geometry.face_count == 0,
        "Expected the stock pond's empty collision Geometry"
    );
    let source_properties = source_geometry.properties();
    for (key, value) in [("class", "pond"), ("autocenter", "0")] {
        ensure!(
            source_properties
                .iter()
                .any(|(n, v)| n == key && v == value)
                && geometry
                    .properties
                    .iter()
                    .any(|(n, v)| n == key && v == value),
            "Missing fixed-origin pond Geometry property: {key}"
        );
    }
    let compiled = odol::read(bytes, |_, resolution| resolution != GEOMETRY)?;
    ensure!(
        compiled
            .iter()
            .map(|lod| lod.resolution)
            .eq([1., MEMORY, ROADWAY]),
        "Native water decoder did not read all requested LODs"
    );
    let source_memory = &source.lods[2];
    let memory = &compiled[1];
    ensure!(
        source_memory.faces.is_empty()
            && memory.faces.is_empty()
            && source_memory.points.len() == 4
            && memory.vertices.len() == 4,
        "Expected four position-only Memory points"
    );
    let before = source_memory
        .points
        .iter()
        .map(|point| {
            let (x, y, z) = point.coords;
            key([x, y, z])
        })
        .collect::<Result<BTreeSet<_>>>()?;
    let after = memory
        .vertices
        .iter()
        .copied()
        .map(key)
        .collect::<Result<BTreeSet<_>>>()?;
    ensure!(
        before.len() == 4 && before == after,
        "Native Memory points changed"
    );

    compare_faces(
        &source.lods[3],
        &compiled[2],
        triangles,
        ROADWAY_TEXTURE,
        "",
    )
    .context("Verifying native Roadway")?;
    compare_faces(
        &source.lods[0],
        &compiled[0],
        triangles,
        RENDER_TEXTURE,
        RENDER_MATERIAL,
    )
    .context("Verifying native visual surface")?;
    Ok(())
}

fn hashes<'a>(bytes: &'a [u8], build: &Path) -> Result<BTreeMap<PathBuf, &'a str>> {
    let mut result = BTreeMap::new();
    for line in std::str::from_utf8(bytes)?.lines() {
        let (digest, path) = line
            .split_once("  ")
            .context("Malformed compiler SHA-256 row")?;
        let path = PathBuf::from(path);
        ensure!(
            digest.len() == 64
                && digest
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
                && path.is_absolute()
                && path.starts_with(build)
                && result.insert(path, digest).is_none(),
            "Invalid or repeated compiler receipt path"
        );
    }
    Ok(result)
}

fn pinned(path: &Path, receipts: &BTreeMap<PathBuf, &str>) -> Result<Vec<u8>> {
    let expected = receipts
        .get(path)
        .with_context(|| format!("Unpinned input {}", path.display()))?;
    let bytes = file(path)?;
    ensure!(
        sha(&bytes) == *expected,
        "Compiler receipt mismatch: {}",
        path.display()
    );
    Ok(bytes)
}

fn exit_logged(log: &str, prefix: &str) -> Result<i32> {
    let mut values = log.lines().filter_map(|line| line.strip_prefix(prefix));
    let value = values.next().with_context(|| format!("Missing {prefix}"))?;
    ensure!(values.next().is_none(), "Repeated {prefix}");
    Ok(value.trim().parse()?)
}

fn report(build: &Path) -> Result<Value> {
    let build = fs::canonicalize(build)?;
    let log_bytes = file(&build.join("binarize-direct.log"))?;
    let log = std::str::from_utf8(&log_bytes)?;
    let status_bytes = file(&build.join("binarize-direct.exit"))?;
    let proton_exit: i32 = std::str::from_utf8(&status_bytes)?.trim().parse()?;
    let windows_exit = exit_logged(log, "Windows compiler exit: ")?;
    ensure!(
        proton_exit == 0 && windows_exit == 0 && exit_logged(log, "Proton exit: ")? == proton_exit,
        "Water compiler did not succeed (Windows {windows_exit}, Proton {proton_exit})"
    );
    let input_bytes = file(&build.join("inputs.sha256"))?;
    let output_bytes = file(&build.join("output.sha256"))?;
    let inputs = hashes(&input_bytes, &build)?;
    let outputs = hashes(&output_bytes, &build)?;
    let compiler_path = build.join("Binarize/binarize.exe");
    let compiler_sha = sha(&pinned(&compiler_path, &inputs)?);

    let stage_bytes = file(&build.join("water-compiler-input.json"))?;
    let stage: Value = serde_json::from_slice(&stage_bytes)?;
    let surface_bytes = pinned(&build.join("source-surface.json"), &inputs)?;
    let source_surface_sha = sha(&surface_bytes);
    let source_surface: Value = serde_json::from_slice(&surface_bytes)?;
    let source_bytes = pinned(&build.join("source-models.json"), &inputs)?;
    let source_sha = sha(&source_bytes);
    let source: Value = serde_json::from_slice(&source_bytes)?;
    let reach = name(&stage["waterFolder"])?;
    ensure!(
        stage["format"] == "berlin-water-compiler-input-1"
            && stage["nativeCompilationPending"] == true
            && stage["sourceSurfaceSha256"] == source_surface_sha
            && stage["sourceModelProofSha256"] == source_sha
            && source_surface["version"] == 1
            && source_surface["world"] == "berlinfull"
            && source_surface["reachName"] == reach
            && source_surface["nativeStatus"] == "source_fixture_only"
            && source_surface["terrainBedWritten"] == false
            && source["sourceManifestSha256"] == source_surface_sha
            && source["world"] == "berlinfull"
            && source["geometryClass"] == "pond"
            && source["status"] == "mlod_source_readback_only"
            && source["lods"] == json!(["Resolution 1", "Geometry", "Memory", "Roadway"])
            && path_value(&source["roadwayTexture"]) == ROADWAY_TEXTURE
            && path_value(&source["renderTexture"]) == RENDER_TEXTURE
            && path_value(&source["renderMaterial"]) == RENDER_MATERIAL,
        "Compiler input does not match the surveyed pond source receipts"
    );

    let project = build.join("project");
    let mut resources = BTreeMap::new();
    for resource in [ROADWAY_TEXTURE, RENDER_TEXTURE, RENDER_MATERIAL] {
        let mut paths = inputs.keys().filter(|path| {
            path.strip_prefix(&project)
                .ok()
                .and_then(Path::to_str)
                .is_some_and(|path| path_key(path) == resource)
        });
        let path = paths
            .next()
            .with_context(|| format!("Missing compiler resource {resource}"))?;
        ensure!(
            paths.next().is_none(),
            "Duplicate compiler resource {resource}"
        );
        resources.insert(resource, sha(&pinned(path, &inputs)?));
    }

    let tiles = source_surface["tiles"]
        .as_array()
        .context("Missing surveyed water tiles")?;
    let source_tiles = source["tiles"]
        .as_array()
        .context("Missing water MLOD proofs")?;
    ensure!(
        !tiles.is_empty()
            && tiles.len() == source_tiles.len()
            && tiles.len() == outputs.len()
            && stage["models"].as_u64() == Some(tiles.len() as u64),
        "Water compiler model inventory differs"
    );
    let output_dir = build.join("output");
    ensure!(
        fs::read_dir(&output_dir)?
            .map(|row| row.map(|entry| entry.path()))
            .collect::<std::io::Result<BTreeSet<_>>>()?
            == outputs.keys().cloned().collect(),
        "Water compiler output directory differs from the receipt"
    );
    let mut seen = BTreeSet::new();
    let mut models = Vec::new();
    for (tile, source_tile) in tiles.iter().zip(source_tiles) {
        let id = name(&tile["id"])?;
        let model = format!("riffy/berlinfull/models/water/{reach}/{id}.p3d");
        let triangles = tile["triangles"]
            .as_u64()
            .and_then(|n| usize::try_from(n).ok())
            .filter(|&n| (1..=u16::MAX as usize).contains(&n))
            .context("Invalid water face count")?;
        let output = output_dir.join(format!("{id}.p3d"));
        ensure!(
            seen.insert(output.clone())
                && tile["model"] == model
                && source_tile["model"] == model
                && tile["dayzXYZ"] == source_tile["dayzXYZ"]
                && tile["triangles"] == source_tile["triangles"],
            "Source water tile identity differs for {id}"
        );
        let source_mlod = pinned(&project.join(&model), &inputs)?;
        let source_mlod_sha = sha(&source_mlod);
        ensure!(
            source_tile["sourceMlodSha256"] == source_mlod_sha,
            "Changed water MLOD {id}"
        );
        let editable = P3D::read(&mut Cursor::new(&source_mlod))
            .map_err(|error| anyhow::anyhow!("{error}"))?;
        let native = pinned(&output, &outputs)?;
        verify_model(&editable, &native, triangles).with_context(|| format!("Verifying {id}"))?;
        models.push(json!({"model": model, "nativeSha256": sha(&native),
            "sourceMlodSha256": source_mlod_sha, "modelCenter": [0., 0., 0.],
            "roadwayDirectedFaceCount": triangles, "memoryPointCount": 4,
            "renderDirectedFaceCount": triangles}));
    }
    Ok(json!({
        "format": "berlin-water-native-odol-1",
        "sourceSurfaceSha256": source_surface_sha, "sourceModelProofSha256": source_sha,
        "waterCompilerInputSha256": sha(&stage_bytes), "inputsSha256": sha(&input_bytes),
        "outputsSha256": sha(&output_bytes), "compilerSha256": compiler_sha, "compilerLogSha256": sha(&log_bytes),
        "compilerResourceSha256": resources, "windowsCompilerExit": windows_exit, "protonExit": proton_exit,
        "geometryClass": "pond", "roadwayTexture": ROADWAY_TEXTURE,
        "renderTexture": RENDER_TEXTURE, "renderMaterial": RENDER_MATERIAL,
        "verifiedModels": models.len(), "models": models, "nativeWaterAcceptancePending": true,
    }))
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(Into::into).collect();
    let [build] = args.as_slice() else {
        anyhow::bail!("Usage: verify_water_odol STAGED_COMPILER_BUILD");
    };
    let result = report(build)?;
    let mut stdout = io::stdout().lock();
    serde_json::to_writer_pretty(&mut stdout, &result)?;
    writeln!(stdout)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn directed_faces_normalize_only_cyclic_order_and_expected_native_flip() {
        let source = [[0., 0., 0.], [1., 0., 0.], [0., 0., 2.]];
        let mut native = source;
        native.reverse();
        native.rotate_left(1);
        native[0][1] = -0.;
        assert_eq!(
            directed_face(source, false).unwrap(),
            directed_face(native, true).unwrap()
        );
        assert!(directed_face(source, true).is_err());
        native[1][1] = 0.001;
        assert!(directed_face(native, true).is_err());
    }
}
