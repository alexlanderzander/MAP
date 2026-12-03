//! Verify the native compiler receipts, model origin and directed surfaces of surveyed roads.
use anyhow::{bail, ensure, Context, Result};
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
const ROADWAY: f32 = 3e15;
const ROADWAY_TEXTURE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
const MODEL_PREFIX: &str = "riffy/berlinfull/models/streets";

type FaceKey = ([[u32; 3]; 3], String);

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn directed_face(mut coordinates: [[f32; 3]; 3], texture: &str, native: bool) -> Result<FaceKey> {
    ensure!(
        coordinates
            .iter()
            .flatten()
            .all(|v| v.is_finite() && v.abs() <= 8192.),
        "Invalid road vertex"
    );
    let [a, b, c] = coordinates.map(|point| point.map(f64::from));
    let normal_y = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]);
    // Both formats use X east, Y elevation and Z north. Compiled ODOL stores
    // the opposite directed corner order from the editable MLOD.
    ensure!(
        if native { normal_y > 0. } else { normal_y < 0. },
        "Road face is degenerate or has the wrong {:?} winding",
        if native { "ODOL" } else { "MLOD" }
    );
    if native {
        coordinates.reverse();
    }
    let mut keys = coordinates.map(|point| point.map(|v| if v == 0. { 0 } else { v.to_bits() }));
    let first = keys
        .iter()
        .enumerate()
        .min_by_key(|(_, value)| *value)
        .context("Empty road face")?
        .0;
    keys.rotate_left(first);
    Ok((keys, texture.to_ascii_lowercase()))
}

fn source_faces(lod: &LOD) -> Result<Vec<FaceKey>> {
    lod.faces
        .iter()
        .map(|face| {
            ensure!(
                face.vertices.len() == 3 && face.material.is_empty(),
                "Invalid authored road face"
            );
            let mut points = [[0.; 3]; 3];
            for (out, vertex) in points.iter_mut().zip(&face.vertices) {
                let (x, y, z) = lod
                    .points
                    .get(vertex.point_index as usize)
                    .context("Invalid source road vertex index")?
                    .coords;
                *out = [x, y, z];
            }
            directed_face(points, &face.texture, false)
        })
        .collect()
}

fn native_faces(lod: &odol::Lod) -> Result<Vec<FaceKey>> {
    ensure!(
        lod.face_textures.len() == lod.faces.len(),
        "Native road texture count differs"
    );
    lod.faces
        .iter()
        .zip(&lod.face_textures)
        .map(|(face, &texture_id)| {
            ensure!(face.len() == 3, "Native road face is not a triangle");
            let texture = lod
                .textures
                .get(usize::from(texture_id))
                .context("Native road face lost its texture")?;
            let mut points = [[0.; 3]; 3];
            for (out, &index) in points.iter_mut().zip(face) {
                *out = *lod
                    .vertices
                    .get(usize::from(index))
                    .context("Invalid native road vertex index")?;
            }
            directed_face(points, texture, true)
        })
        .collect()
}

fn check_faces(source: &LOD, native: &odol::Lod, projected_triangles: usize) -> Result<()> {
    let mut before = source_faces(source)?;
    let mut after = native_faces(native)?;
    ensure!(
        before.len() == projected_triangles
            && after.len() == projected_triangles
            && projected_triangles > 0,
        "Road face count differs ({} source / {} native / {projected_triangles} surveyed)",
        before.len(),
        after.len()
    );
    if source.resolution == ROADWAY {
        ensure!(
            before.iter().all(|(_, texture)| texture == ROADWAY_TEXTURE)
                && after.iter().all(|(_, texture)| texture == ROADWAY_TEXTURE),
            "The road lost the stock concrete Roadway texture"
        );
    }
    before.sort_unstable();
    after.sort_unstable();
    ensure!(
        before == after,
        "Directed road faces or textures differ after native winding normalization"
    );
    Ok(())
}

fn verify(source: &P3D, bytes: &[u8], triangles: usize) -> Result<()> {
    let properties = Odol::read(&mut Cursor::new(bytes))?;
    let model_info = parse_odol_header(bytes).context("Missing native model center")?;
    ensure!(
        properties.version == 56
            && properties.property_class == "road"
            && properties.mass == 0.
            && model_info.center == [0.; 3],
        "Expected an ODOL v56 road with zero rigid mass and unchanged model center"
    );
    let resolutions = [0., GEOMETRY, ROADWAY];
    ensure!(
        source.lods.iter().map(|lod| lod.resolution).eq(resolutions)
            && properties
                .lods
                .iter()
                .map(|lod| lod.resolution)
                .eq(resolutions),
        "Expected one Resolution 0, one Geometry and one Roadway LOD"
    );
    let geometry = &properties.lods[1];
    ensure!(
        geometry.vertex_count == 0
            && geometry.face_count == 0
            && geometry
                .properties
                .iter()
                .any(|(key, value)| key == "autocenter" && value == "0")
            && source.lods[1].faces.is_empty()
            && source.lods[1].points.is_empty(),
        "Expected empty, fixed-origin Geometry"
    );
    for lod in &properties.lods[..2] {
        ensure!(
            ["class", "map"].iter().all(|key| lod
                .properties
                .iter()
                .any(|(name, value)| name == key && value == "road")),
            "Compiled road lost class or map property"
        );
    }
    let compiled = odol::read(bytes, |_, resolution| {
        resolution == 0. || resolution == ROADWAY
    })?;
    for index in [0, 2] {
        let lod = &source.lods[index];
        let native = compiled
            .iter()
            .find(|row| row.resolution == lod.resolution)
            .context("Missing native road surface")?;
        check_faces(lod, native, triangles).with_context(|| lod.name())?;
    }
    Ok(())
}

fn hashes(bytes: &[u8]) -> Result<BTreeMap<PathBuf, &str>> {
    let mut result = BTreeMap::new();
    for line in std::str::from_utf8(bytes)?.lines() {
        let (sha, path) = line
            .split_once("  ")
            .context("Malformed compiler SHA-256 row")?;
        let path = PathBuf::from(path);
        ensure!(
            sha.len() == 64
                && sha
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
                && path.is_absolute()
                && result.insert(path, sha).is_none(),
            "Invalid or repeated compiler receipt path"
        );
    }
    Ok(result)
}

fn exit_logged(log: &str, prefix: &str) -> Result<i32> {
    let mut values = log.lines().filter_map(|line| line.strip_prefix(prefix));
    let value = values.next().with_context(|| format!("Missing {prefix}"))?;
    ensure!(values.next().is_none(), "Repeated {prefix}");
    Ok(value.trim().parse()?)
}

fn native_completion_marker(build: &Path) -> Result<Vec<u8>> {
    let mut markers = Vec::new();
    for entry in fs::read_dir(build)? {
        let entry = entry?;
        if entry
            .file_name()
            .to_string_lossy()
            .starts_with("binarize-native.")
        {
            markers.push(entry);
        }
    }
    let [marker] = markers.as_slice() else {
        bail!("Expected exactly one independent Windows compiler completion marker");
    };
    ensure!(
        marker.file_type()?.is_file(),
        "Windows compiler completion marker must be a regular file"
    );
    let bytes = fs::read(marker.path())?;
    ensure!(
        bytes == b"0\r\n",
        "Windows compiler completion marker must record exit 0"
    );
    Ok(bytes)
}

fn read_report(source: &Path, build: &Path, recover_proton_exit: bool) -> Result<Value> {
    let build = fs::canonicalize(build)?;
    let log = fs::read_to_string(build.join("binarize-direct.log"))?;
    let exit_file = fs::read_to_string(build.join("binarize-direct.exit"))?;
    let proton_exit: i32 = exit_file.trim().parse()?;
    let windows_exit = exit_logged(&log, "Windows compiler exit: ")?;
    let recovered = recover_proton_exit && exit_file == "247\n";
    ensure!(
        (proton_exit == 0 || recovered)
            && windows_exit == 0
            && exit_logged(&log, "Proton exit: ")? == proton_exit,
        "Road compiler did not succeed (Windows {windows_exit}, Proton {proton_exit})"
    );
    let completion = if recovered {
        let marker = native_completion_marker(&build)?;
        Some(json!({
            "protonExit": proton_exit,
            "windowsCompilerExit": windows_exit,
            "compilerLogSha256": sha(log.as_bytes()),
            "exitFileSha256": sha(exit_file.as_bytes()),
            "nativeCompletionMarkerSha256": sha(&marker),
        }))
    } else {
        None
    };
    let input_bytes = fs::read(build.join("inputs.sha256"))?;
    let output_bytes = fs::read(build.join("output.sha256"))?;
    let inputs = hashes(&input_bytes)?;
    let mut outputs = hashes(&output_bytes)?;
    let compiler_path = build.join("Binarize/binarize.exe");
    let compiler_sha = sha(&fs::read(&compiler_path)?);
    ensure!(
        inputs.get(&compiler_path) == Some(&compiler_sha.as_str()),
        "Compiler changed after build"
    );

    let manifest = fs::read(source.join("manifest.json"))?;
    let manifest_sha = sha(&manifest);
    if recovered {
        ensure!(
            inputs.get(&build.join("src/manifest.json")) == Some(&manifest_sha.as_str())
                && fs::read(build.join("src/manifest.json"))? == manifest,
            "Road cohort manifest differs from the pinned compiler input"
        );
    }
    let plan: Value = serde_json::from_slice(&manifest)?;
    ensure!(
        plan["format"] == "berlin-street-native-mlod-1"
            && plan["status"] == "mlod_source_readback_only"
            && plan["world"] == "berlinfull"
            && plan["modelPrefix"] == MODEL_PREFIX,
        "Invalid native road source manifest"
    );
    let tiles = plan["tiles"]
        .as_array()
        .context("Missing road source tiles")?;
    ensure!(
        !tiles.is_empty() && tiles.len() == outputs.len(),
        "Road compiler model count differs"
    );
    let output_dir = build.join("output");
    let observed = fs::read_dir(&output_dir)?
        .map(|entry| {
            let entry = entry?;
            if recovered {
                ensure!(
                    entry.file_type()?.is_file(),
                    "Native road output must be a regular file"
                );
            }
            Ok(entry.path())
        })
        .collect::<Result<BTreeSet<_>>>()?;
    ensure!(
        observed.iter().eq(outputs.keys()),
        "Native output directory differs from the compiler receipt"
    );
    let mut reports = Vec::with_capacity(tiles.len());
    for tile in tiles {
        let name = tile["name"]
            .as_str()
            .filter(|name| {
                name.starts_with("berlin_road_")
                    && name
                        .bytes()
                        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
            })
            .context("Invalid road tile name")?;
        let id = format!("{name}.p3d");
        let model = format!("{MODEL_PREFIX}/{id}");
        let file = format!("models/{id}");
        ensure!(
            tile["model"] == model && tile["file"] == file,
            "Road paths differ for {name}"
        );
        let source_bytes = fs::read(source.join(file))?;
        let source_sha = sha(&source_bytes);
        let staged = build.join("project").join(&model);
        ensure!(
            tile["sha256"] == source_sha
                && inputs.get(&staged) == Some(&source_sha.as_str())
                && sha(&fs::read(&staged)?) == source_sha,
            "Authored road differs from its manifest or compiler input: {name}"
        );
        let target = output_dir.join(&id);
        let native = fs::read(&target)?;
        let native_sha = sha(&native);
        ensure!(
            outputs.remove(&target) == Some(native_sha.as_str()),
            "Changed or repeated compiled model: {name}"
        );
        let triangles = usize::try_from(
            tile["triangles"]
                .as_u64()
                .context("Missing surveyed face count")?,
        )?;
        let model_src = P3D::read(&mut source_bytes.as_slice())
            .with_context(|| format!("Reading source {name}"))?;
        verify(&model_src, &native, triangles).with_context(|| format!("Verifying {name}"))?;
        reports.push(json!({
            "name": name, "model": model, "mlodSha256": source_sha, "odolSha256": native_sha,
            "dayzXYZ": tile["dayzXYZ"], "modelCenter": [0., 0., 0.],
            "resolution0Faces": triangles, "roadwayFaces": triangles, "geometryFaces": 0,
        }));
    }
    ensure!(
        outputs.is_empty(),
        "Compiler output contains unverified roads"
    );
    let mut report = json!({
        "format": "berlin-street-native-odol-1", "status": "verified_exact_native_road_models",
        "world": plan["world"], "terrainSha256": plan["terrainSha256"],
        "sourceManifestSha256": manifest_sha, "binarizeSha256": compiler_sha,
        "compilerInputsSha256": sha(&input_bytes), "compilerOutputsSha256": sha(&output_bytes),
        "windowsCompilerExit": windows_exit, "protonExit": proton_exit,
        "roadwayTexture": ROADWAY_TEXTURE, "verifiedModelCount": reports.len(), "models": reports,
    });
    if let Some(completion) = completion {
        report["nativeCompletion"] = completion;
    }
    Ok(report)
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let (source, build, recover_proton_exit) = match args.as_slice() {
        [source, build] => (source, build, false),
        [flag, source, build] if flag.as_os_str() == "--recover-proton-exit" => (source, build, true),
        _ => bail!("Usage: verify_road_odol [--recover-proton-exit] MLOD_OUTPUT_DIRECTORY BINARIZE_BUILD_DIRECTORY"),
    };
    let mut output = io::BufWriter::new(io::stdout().lock());
    serde_json::to_writer_pretty(
        &mut output,
        &read_report(source, build, recover_proton_exit)?,
    )?;
    writeln!(output)?;
    output.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_native_winding_but_rejects_an_altered_face() -> Result<()> {
        let (a, b, c) = ([0., -0., 0.], [2., 0.1, 0.], [0., 0.2, 1.]);
        let source = directed_face([a, b, c], ROADWAY_TEXTURE, false)?;
        let native = directed_face([a, c, b], ROADWAY_TEXTURE, true)?;
        assert_eq!(source, native);
        assert!(directed_face([a, b, c], ROADWAY_TEXTURE, true).is_err());
        let moved = directed_face([a, c, [2., 0.1001, 0.]], ROADWAY_TEXTURE, true)?;
        assert_ne!(source, moved);
        assert_ne!(source, directed_face([a, c, b], "other.paa", true)?);
        Ok(())
    }

    #[test]
    fn requires_both_unambiguous_compiler_statuses() -> Result<()> {
        assert_eq!(
            exit_logged(
                "Proton exit: 0\nWindows compiler exit: 0\n",
                "Windows compiler exit: "
            )?,
            0
        );
        assert!(exit_logged("Proton exit: 0", "Windows compiler exit: ").is_err());
        assert!(exit_logged("Proton exit: 0\nProton exit: 247\n", "Proton exit: ").is_err());
        Ok(())
    }
}
