//! Verify the compiled animation and moving selections of the Potsdamer source fixture.

use anyhow::{ensure, Context, Result};
use dayzmake_core::{odol::Odol, p3d::P3D};
use dz_core::model_info::parse_odol_header;
use forest_core::odol::{self, Lod};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    ffi::OsStr,
    fs,
    io::{Cursor, Read},
    path::{Path, PathBuf},
};

const WALL: f32 = 1e13;
const MEMORY: f32 = 1e15;
const ROADWAY: f32 = 3e15;
const VIEW: f32 = 6e15;
const FIRE: f32 = 7e15;
const CLOSE: f32 = 0.0005;
const COLOR: &str = "#(argb,8,8,3)color(0.25,0.16,0.09,1,co)";
const COLLISION_LODS: [(&str, f32); 3] = [
    ("Geometry", WALL),
    ("View Geometry", VIEW),
    ("Fire Geometry", FIRE),
];
const HUTH_ID: &str = "DEBE01YYK0002LW7";
const HUTH_NAME: &str = "berlin_debe01yyk0002lw7";
const HUTH_FILE: &str = "berlin_debe01yyk0002lw7.p3d";
const HUTH_TILE: &str = "lod2_389_5818";
const HUTH_SKELETON: &str = "BerlinHausHuthDoorSkeleton";

type Coord = [f32; 3];

fn point(value: &Value) -> Result<Coord> {
    let array = value.as_array().context("Expected a source coordinate")?;
    ensure!(array.len() == 3, "Wrong coordinate dimensions");
    let mut result = [0.; 3];
    for (out, input) in result.iter_mut().zip(array) {
        *out = input.as_f64().context("Invalid source coordinate")? as f32;
    }
    let [e, n, h] = result;
    Ok([e, h, n])
}

fn same(a: Coord, b: Coord) -> bool {
    a.iter().zip(b).all(|(&x, y)| (x - y).abs() <= CLOSE)
}

fn selection(lod: &Lod, name: &str) -> Result<Vec<u16>> {
    let mut found = lod
        .selections
        .iter()
        .filter(|(key, _)| key.eq_ignore_ascii_case(name));
    let (_, values) = found
        .next()
        .with_context(|| format!("Missing selection {name}"))?;
    ensure!(found.next().is_none(), "Duplicate selection {name}");
    let mut indices = values.clone();
    indices.sort_unstable();
    indices.dedup();
    Ok(indices)
}

fn positions(lod: &Lod, indices: &[u16]) -> Result<Vec<Coord>> {
    indices
        .iter()
        .map(|&i| {
            lod.vertices
                .get(i as usize)
                .copied()
                .context("Selection contains an invalid vertex")
        })
        .collect()
}

fn matching(a: &[Coord], b: &[Coord]) -> bool {
    a.iter().all(|&p| b.iter().any(|&q| same(p, q)))
        && b.iter().all(|&p| a.iter().any(|&q| same(p, q)))
}

fn visible_leaf(lod: &Lod, slab: &[Coord]) -> Result<usize> {
    let direct = selection(lod, "door1")?;
    // Both the stock house and this animation use a sectional visual selection.
    // In that format there is no direct vertex array behind the selection name.
    if !direct.is_empty() {
        ensure!(
            matching(&positions(lod, &direct)?, slab),
            "Visual selection includes other geometry"
        );
    }
    let color = lod
        .textures
        .iter()
        .position(|name| name.eq_ignore_ascii_case(COLOR))
        .context("The original door faces lost their visible material")?;
    let faces = lod
        .faces
        .iter()
        .zip(&lod.face_textures)
        .filter_map(|(face, &texture)| (texture as usize == color).then_some(face))
        .collect::<Vec<_>>();
    ensure!(
        faces.len() == 6,
        "The original door lost its six visible faces"
    );
    let indices = faces
        .iter()
        .flat_map(|face| face.iter().copied())
        .collect::<Vec<_>>();
    ensure!(
        matching(&positions(lod, &indices)?, slab),
        "Visible leaf locations changed"
    );
    Ok(faces.len())
}

fn animation_geometry(
    bytes: &[u8],
    name: &str,
    source: &str,
    lod_count: usize,
) -> Result<([f32; 2], Vec<[f32; 6]>)> {
    // ODOL v56 kind-0 records place two angles after the range and source address.
    // The metadata parser has already verified the animation table and names.
    let mut prefix = vec![0; 4];
    prefix.extend_from_slice(name.as_bytes());
    prefix.push(0);
    prefix.extend_from_slice(source.as_bytes());
    prefix.push(0);
    let mut matches = bytes
        .windows(prefix.len())
        .enumerate()
        .filter_map(|(offset, window)| (window == prefix).then_some(offset));
    let start = matches.next().context("Rotation record is missing")? + prefix.len() + 20;
    ensure!(matches.next().is_none(), "Rotation record is ambiguous");
    let mut input = bytes.get(start..).context("Short rotation record")?;
    let angles = [
        f32::from_bits(word(&mut input)?),
        f32::from_bits(word(&mut input)?),
    ];
    ensure!(
        word(&mut input)? as usize == lod_count,
        "Wrong number of native rotation LOD blocks"
    );
    for _ in 0..lod_count {
        let links = [word(&mut input)?, word(&mut input)?, word(&mut input)?];
        ensure!(
            links == [1, 1, 0],
            "The rotation is not linked to the single native door bone"
        );
    }
    let mut axes = Vec::new();
    for _ in 0..lod_count {
        ensure!(
            word(&mut input)? == 0,
            "A compiled LOD does not use the door bone"
        );
        let mut axis = [0.; 6];
        for value in &mut axis {
            *value = f32::from_bits(word(&mut input)?);
        }
        axes.push(axis);
    }
    Ok((angles, axes))
}

fn word(input: &mut &[u8]) -> Result<u32> {
    let mut bytes = [0; 4];
    input.read_exact(&mut bytes)?;
    Ok(u32::from_le_bytes(bytes))
}

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

struct HausHuth {
    original_model: P3D,
    door_model: P3D,
    visual_lods: Vec<f32>,
    moving_components: Vec<String>,
    roadway_faces: usize,
    angle: f32,
    source_proof_sha: String,
    manifest_sha: String,
}

fn verify_huth_sources(plan: &[u8], proof: &Path, manifest: &Path) -> Result<HausHuth> {
    let plan_data: Value = serde_json::from_slice(plan)?;
    let proof_raw = fs::read(proof)?;
    let manifest_raw = fs::read(manifest)?;
    let source_proof: Value = serde_json::from_slice(&proof_raw)?;
    let manifest_data: Value = serde_json::from_slice(&manifest_raw)?;
    let manifest_sha = sha(&manifest_raw);
    let native_asset = format!(r"riffy\berlinfull\models\city\{HUTH_TILE}\{HUTH_FILE}");
    ensure!(
        plan_data["version"] == 1
            && plan_data["id"] == HUTH_ID
            && plan_data["name"] == HUTH_NAME
            && plan_data["className"] == format!("Land_{HUTH_NAME}")
            && plan_data["nativeModelPath"] == native_asset
            && plan_data["selection"] == "door1"
            && plan_data["localAxisOrder"] == "east_north_up_m"
            && plan_data["openRadians"] == std::f64::consts::FRAC_PI_2
            && plan_data["proof"]["nativeAnimationTested"] == false
            && source_proof["source_only"] == true
            && source_proof["roadway_unchanged"] == true
            && source_proof["original_geometry_unchanged"] == true
            && source_proof["root_prefix"] == "riffy/berlinfull/models/city"
            && source_proof["native_asset"] == native_asset
            && source_proof["world_anchor"] == plan_data["dayzXYZ"]
            && source_proof["door_plan_sha256"] == sha(plan)
            && source_proof["swept_dimensions"] == plan_data["proof"]
            && source_proof["model_manifest_sha256"] == manifest_sha
            && plan_data["modelManifestSha256"] == manifest_sha
            && manifest_data["format"] == "berlin-city-direct-mlod-1"
            && source_proof["base_geometry_sha256"] == plan_data["baseGeometrySha256"]
            && manifest_data["sourceGeometrySha256"] == plan_data["baseGeometrySha256"]
            && source_proof["base_mlod_sha256"] == plan_data["baseMlodSha256"]
            && source_proof["memory"] == json!(["door1_axis", "door1_action", "door1"]),
        "Haus Huth proof, plan and manifest do not bind the same door and building"
    );
    let rows = manifest_data["buildings"]
        .as_array()
        .context("Missing MLOD manifest buildings")?;
    let mut matching_rows = rows.iter().filter(|row| row["cityGmlId"] == HUTH_ID);
    let house = matching_rows.next().context("Haus Huth is absent")?;
    ensure!(
        matching_rows.next().is_none()
            && house["tile"] == "LoD2_389_5818"
            && house["file"] == format!("models/{HUTH_FILE}")
            && house["sha256"] == plan_data["baseMlodSha256"]
            && ["name", "className", "nativeModelPath", "dayzXYZ"]
                .iter()
                .all(|&key| !house[key].is_null() && house[key] == plan_data[key]),
        "Manifest entry differs from the original Haus Huth building"
    );
    let lods = house["lods"]
        .as_object()
        .context("Missing MLOD manifest LODs")?;
    let mut visual_lods = vec![1.];
    let mut expected_lods = vec!["Resolution 1"];
    if lods.contains_key("Resolution 3") {
        visual_lods.push(3.);
        expected_lods.push("Resolution 3");
    }
    expected_lods.extend(COLLISION_LODS.iter().map(|(name, _)| *name));
    ensure!(
        source_proof["animated_lods"] == json!(expected_lods)
            && lods.len() == expected_lods.len() + 1
            && lods.contains_key("Roadway")
            && expected_lods.iter().all(|&name| lods.contains_key(name)),
        "Haus Huth LOD inventory differs from the independently read original MLOD"
    );
    let roadway_faces = house["lods"]["Roadway"]["faces"]
        .as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .filter(|&n| n > 0)
        .context("Original MLOD has no Roadway faces")?;
    let original_mlod = fs::read(
        manifest
            .parent()
            .context("Missing MLOD directory")?
            .join("models")
            .join(HUTH_FILE),
    )?;
    let source_addon = proof
        .parent()
        .context("Missing source proof directory")?
        .join("addon");
    let source_tile = source_addon.join(HUTH_TILE);
    let native_mlod = fs::read(source_tile.join(HUTH_FILE))?;
    let model_cfg = fs::read(source_tile.join("model.cfg"))?;
    let vehicle_cfg = fs::read(source_addon.join("config.cpp"))?;
    ensure!(
        house["sha256"] == sha(&original_mlod)
            && source_proof["source_mlod_sha256"] == sha(&native_mlod)
            && source_proof["model_config_sha256"] == sha(&model_cfg)
            && source_proof["vehicle_config_sha256"] == sha(&vehicle_cfg),
        "Haus Huth source mesh or configurations changed since the proof"
    );
    let vehicle_cfg = std::str::from_utf8(&vehicle_cfg)?;
    for (field, value) in [
        ("soundPos", "door1_action"),
        ("soundOpen", "doorWoodFrontOpen"),
        ("soundClose", "doorWoodFrontClose"),
        ("soundLocked", "doorWoodFrontRattle"),
        ("soundOpenABit", "doorWoodFrontOpenABit"),
    ] {
        ensure!(
            vehicle_cfg.contains(&format!(r#"{field} = "{value}";"#)),
            "Haus Huth source config has an inconsistent door sound field: {field}"
        );
    }
    let original = P3D::read(&mut original_mlod.as_slice())
        .map_err(|error| anyhow::anyhow!("Reading original Haus Huth MLOD: {error}"))?;
    let moving_components = COLLISION_LODS
        .iter()
        .map(|&(name, resolution)| {
            let lod = original
                .lods
                .iter()
                .find(|lod| lod.resolution == resolution)
                .with_context(|| format!("Original Haus Huth MLOD lacks {name}"))?;
            let existing: Vec<u32> = lod
                .selections()
                .into_iter()
                .filter_map(|selection| {
                    selection
                        .to_ascii_lowercase()
                        .strip_prefix("component")?
                        .parse()
                        .ok()
                })
                .collect();
            let max = existing
                .iter()
                .max()
                .context("Original collision LOD has no components")?;
            ensure!(
                house["lods"][name]["components"] == existing.len(),
                "Original {name} component count differs from the manifest"
            );
            Ok(format!(
                "component{:02}",
                max.checked_add(1).context("Door component overflow")?
            ))
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(HausHuth {
        original_model: original,
        door_model: P3D::read(&mut native_mlod.as_slice())
            .map_err(|error| anyhow::anyhow!("Reading Haus Huth door MLOD: {error}"))?,
        visual_lods,
        moving_components,
        roadway_faces,
        angle: plan_data["openRadians"]
            .as_f64()
            .context("Missing source rotation")? as f32,
        source_proof_sha: sha(&proof_raw),
        manifest_sha,
    })
}

fn directed_face(corners: impl Iterator<Item = Coord>, native: bool) -> Result<Vec<[u32; 3]>> {
    let mut keys = corners
        .map(|point| point.map(|c| if c == 0. { 0 } else { c.to_bits() }))
        .collect::<Vec<_>>();
    ensure!((3..=4).contains(&keys.len()), "Invalid physics face");
    // The ODOL face has the opposite winding from its source MLOD face.
    if native {
        keys.reverse();
    }
    let first = keys
        .iter()
        .enumerate()
        .min_by_key(|(_, point)| **point)
        .map(|(index, _)| index)
        .context("Missing physics face corners")?;
    keys.rotate_left(first);
    Ok(keys)
}

fn verify_physics_model(source: &P3D, compiled: &[Lod]) -> Result<()> {
    for (name, resolution) in COLLISION_LODS.into_iter().chain([("Roadway", ROADWAY)]) {
        let authored = source
            .lods
            .iter()
            .find(|lod| lod.resolution == resolution)
            .with_context(|| format!("Missing source {name} geometry"))?;
        let native = compiled
            .iter()
            .find(|lod| lod.resolution == resolution)
            .with_context(|| format!("Missing native {name} geometry"))?;
        let mut expected = Vec::new();
        for face in &authored.faces {
            let corners = face
                .vertices
                .iter()
                .map(|vertex| {
                    let p = authored
                        .points
                        .get(vertex.point_index as usize)
                        .context("Invalid source physics vertex")?;
                    let (x, y, z) = p.coords;
                    Ok([x, y, z])
                })
                .collect::<Result<Vec<_>>>()?;
            expected.push(directed_face(corners.into_iter(), false)?);
        }
        let mut found = Vec::new();
        for face in &native.faces {
            let corners = positions(native, face)?;
            found.push(directed_face(corners.into_iter(), true)?);
        }
        expected.sort_unstable();
        found.sort_unstable();
        ensure!(
            expected == found,
            "Haus Huth native {name} differs from its pinned source model"
        );
    }
    Ok(())
}

fn main() -> Result<()> {
    let paths: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let (base, model, plan, huth_sources) = match paths.as_slice() {
        [base, model, plan] => (base, model, plan, None),
        [base, model, plan, flag, proof, manifest] if flag == Path::new("--haus-huth") => {
            (base, model, plan, Some((proof, manifest)))
        }
        _ => anyhow::bail!("Usage: verify_door_odol ORIGINAL_ODOL NATIVE_DOOR_ODOL DOOR_PLAN_JSON [--haus-huth DOOR_SOURCE_PROOF_JSON ORIGINAL_MLOD_MANIFEST]"),
    };
    let plan_raw = fs::read(plan)?;
    let huth = huth_sources
        .map(|(proof, manifest)| {
            ensure!(
                base.file_name() == Some(OsStr::new(HUTH_FILE))
                    && model.file_name() == Some(OsStr::new(HUTH_FILE)),
                "Both compiled inputs must name the Haus Huth building"
            );
            verify_huth_sources(&plan_raw, proof, manifest)
        })
        .transpose()?;
    let base = fs::read(base)?;
    let bytes = fs::read(model)?;
    let plan: Value = serde_json::from_slice(&plan_raw)?;
    let metadata = Odol::read(&mut Cursor::new(&bytes))?;
    let data = parse_odol_header(&bytes).context("Missing compiled model placement header")?;
    let original = parse_odol_header(&base).context("Missing baseline placement header")?;
    ensure!(
        metadata.version == 56
            && metadata.property_class == "house"
            && metadata
                .skeleton_name
                .eq_ignore_ascii_case(if huth.is_some() {
                    HUTH_SKELETON
                } else {
                    "BerlinPotsdamerDoorSkeleton"
                })
            && metadata.bone_count == 1
            && data.center == original.center,
        "The native house, skeleton or relative model center does not match"
    );
    let [animation] = metadata.animations.as_slice() else {
        anyhow::bail!("Expected exactly one native door animation");
    };
    ensure!(
        animation.kind == 0
            && animation.name.eq_ignore_ascii_case("door1")
            && animation.source == "door1",
        "Wrong compiled animation or native source"
    );
    let (angles, lod_axes) = animation_geometry(
        &bytes,
        &animation.name,
        &animation.source,
        metadata.lods.len(),
    )?;
    ensure!(
        angles[0] == 0.
            && (angles[1]
                - huth
                    .as_ref()
                    .map_or(std::f32::consts::FRAC_PI_2, |fixture| fixture.angle))
            .abs()
                <= 1e-5,
        "Wrong native animation angle"
    );
    let visual_lods = huth
        .as_ref()
        .map_or(&[1.][..], |fixture| fixture.visual_lods.as_slice());
    if huth.is_some() {
        ensure!(
            metadata.lods.len() == visual_lods.len() + COLLISION_LODS.len() + 2,
            "The native Haus Huth has a missing or unexpected LOD"
        );
    }
    let lods = odol::read(&bytes, |_, lod| {
        visual_lods.contains(&lod) || [WALL, MEMORY, ROADWAY, VIEW, FIRE].contains(&lod)
    })?;
    let lod = |resolution| {
        lods.iter()
            .find(|lod| lod.resolution == resolution)
            .context("Lost compiled LOD")
    };
    let memory = lod(MEMORY)?;
    let axis = positions(memory, &selection(memory, "door1_axis")?)?;
    let sound = positions(memory, &selection(memory, "door1_action")?)?;
    let widget = positions(memory, &selection(memory, "door1")?)?;
    ensure!(
        axis.len() == 2
            && sound.len() == 1
            && widget.len() == 1
            && matching(
                &axis,
                &[point(&plan["hinge"][0])?, point(&plan["hinge"][1])?]
            )
            && same(sound[0], point(&plan["sound"])?)
            && same(widget[0], point(&plan["widget"])?),
        "Compiled memory points do not match the entry"
    );
    let hinge = point(&plan["hinge"][0])?;
    ensure!(
        lod_axes.iter().all(
            |&[x, y, z, ax, ay, az]| same([x, y, z], hinge) && same([ax, ay, az], [0., 1., 0.])
        ),
        "The native rotation blocks do not share the verified vertical hinge"
    );
    let y =
        |i| -> Result<f32> { Ok(plan["bounds"][i].as_f64().context("No leaf elevation")? as f32) };
    let mut slab = Vec::new();
    for corner in plan["slabCornersHorizontal"]
        .as_array()
        .context("No slab corners")?
    {
        let e = corner[0].as_f64().context("Invalid slab coordinate")? as f32;
        let n = corner[1].as_f64().context("Invalid slab coordinate")? as f32;
        slab.extend([[e, y(0)?, n], [e, y(1)?, n]]);
    }
    let rendered_faces = visual_lods
        .iter()
        .map(|&resolution| {
            visible_leaf(lod(resolution)?, &slab)
                .with_context(|| format!("Resolution {resolution}"))
        })
        .collect::<Result<Vec<_>>>()?;
    let mut selections = Vec::new();
    for (i, (name, resolution)) in COLLISION_LODS.into_iter().enumerate() {
        let lod = lod(resolution)?;
        let door = selection(lod, "door1")?;
        let component = huth.as_ref().map_or("component36", |fixture| {
            fixture.moving_components[i].as_str()
        });
        ensure!(
            matching(&positions(lod, &door)?, &slab),
            "Door vertex locations differ in {name}"
        );
        ensure!(
            selection(lod, component)? == door,
            "Moving component and door bone differ in {name}"
        );
        selections.push(json!({"lod": name, "doorVertices": door.len(), "component": component}));
    }
    let floor = lod(ROADWAY)?;
    let base_lods = odol::read(&base, |_, resolution| {
        resolution == ROADWAY || huth.is_some() && [WALL, VIEW, FIRE].contains(&resolution)
    })?;
    let before = base_lods
        .iter()
        .find(|lod| lod.resolution == ROADWAY)
        .context("Baseline Roadway missing")?;
    if huth.is_none() {
        ensure!(base_lods.len() == 1, "Baseline Roadway missing");
    }
    ensure!(
        floor.vertices == before.vertices
            && floor.faces == before.faces
            && floor.textures == before.textures
            && floor.face_textures == before.face_textures,
        "The native Roadway differs from the original verified house"
    );
    let mut proof = json!({
        "version": metadata.version, "native_model_sha256": format!("{:x}", Sha256::digest(&bytes)),
        "center": data.center, "skeleton": metadata.skeleton_name,
        "animation": animation.name, "source": animation.source, "angles_radians": angles,
        "axis": axis, "rotation_lod_axes": lod_axes, "sound": sound, "widget": widget,
        "collision_lods": selections,
        "visual_door_faces": rendered_faces[0],
        "baseline_roadway_faces_retained": floor.faces.len(), "engine_animation_tested": false,
    });
    if let Some(fixture) = huth {
        verify_physics_model(&fixture.original_model, &base_lods)?;
        verify_physics_model(&fixture.door_model, &lods)?;
        ensure!(
            floor.faces.len() == fixture.roadway_faces,
            "The native Roadway face count differs from the original MLOD manifest"
        );
        proof["native_asset"] = plan["nativeModelPath"].clone();
        proof["door_source_proof_sha256"] = json!(fixture.source_proof_sha);
        proof["base_model_manifest_sha256"] = json!(fixture.manifest_sha);
        proof["baseline_odol_sha256"] = json!(sha(&base));
        let visible: serde_json::Map<String, Value> = fixture
            .visual_lods
            .iter()
            .zip(rendered_faces)
            .map(|(resolution, faces)| (resolution.to_string(), json!(faces)))
            .collect();
        proof["visual_door_faces_by_resolution"] = Value::Object(visible);
    }
    println!("{}", serde_json::to_string_pretty(&proof)?);
    Ok(())
}
