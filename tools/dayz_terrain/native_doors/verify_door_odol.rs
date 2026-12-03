//! Verify the compiled animation and moving selections of the Potsdamer source fixture.

use anyhow::{ensure, Context, Result};
use dayzmake_core::odol::Odol;
use dz_core::model_info::parse_odol_header;
use forest_core::odol::{self, Lod};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{Cursor, Read},
    path::PathBuf,
};

const WALL: f32 = 1e13;
const MEMORY: f32 = 1e15;
const ROADWAY: f32 = 3e15;
const VIEW: f32 = 6e15;
const FIRE: f32 = 7e15;
const CLOSE: f32 = 0.0005;
const COLOR: &str = "#(argb,8,8,3)color(0.25,0.16,0.09,1,co)";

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

fn main() -> Result<()> {
    let paths: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let [base, model, plan] = paths.as_slice() else {
        anyhow::bail!("Usage: verify_door_odol ORIGINAL_ODOL NATIVE_DOOR_ODOL DOOR_PLAN_JSON");
    };
    let base = fs::read(base)?;
    let bytes = fs::read(model)?;
    let plan: Value = serde_json::from_slice(&fs::read(plan)?)?;
    let metadata = Odol::read(&mut Cursor::new(&bytes))?;
    let data = parse_odol_header(&bytes).context("Missing compiled model placement header")?;
    let original = parse_odol_header(&base).context("Missing baseline placement header")?;
    ensure!(
        metadata.version == 56
            && metadata.property_class == "house"
            && metadata
                .skeleton_name
                .eq_ignore_ascii_case("BerlinPotsdamerDoorSkeleton")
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
        angles[0] == 0. && (angles[1] - std::f32::consts::FRAC_PI_2).abs() <= 1e-5,
        "Wrong native animation angle"
    );
    let lods = odol::read(&bytes, |_, lod| {
        [1., WALL, MEMORY, ROADWAY, VIEW, FIRE].contains(&lod)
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
    let rendered_faces = visible_leaf(lod(1.)?, &slab)?;
    let mut selections = Vec::new();
    for (name, resolution) in [
        ("Geometry", WALL),
        ("View Geometry", VIEW),
        ("Fire Geometry", FIRE),
    ] {
        let lod = lod(resolution)?;
        let door = selection(lod, "door1")?;
        ensure!(
            matching(&positions(lod, &door)?, &slab),
            "Door vertex locations differ in {name}"
        );
        ensure!(
            selection(lod, "component36")? == door,
            "Moving component and door bone differ in {name}"
        );
        selections
            .push(json!({"lod": name, "doorVertices": door.len(), "component": "component36"}));
    }
    let floor = lod(ROADWAY)?;
    let original_floor = odol::read(&base, |_, resolution| resolution == ROADWAY)?;
    let [before] = original_floor.as_slice() else {
        anyhow::bail!("Baseline Roadway missing");
    };
    ensure!(
        floor.vertices == before.vertices
            && floor.faces == before.faces
            && floor.textures == before.textures
            && floor.face_textures == before.face_textures,
        "The native Roadway differs from the original verified house"
    );
    let proof = json!({
        "version": metadata.version, "native_model_sha256": format!("{:x}", Sha256::digest(&bytes)),
        "center": data.center, "skeleton": metadata.skeleton_name,
        "animation": animation.name, "source": animation.source, "angles_radians": angles,
        "axis": axis, "rotation_lod_axes": lod_axes, "sound": sound, "widget": widget,
        "collision_lods": selections,
        "visual_door_faces": rendered_faces,
        "baseline_roadway_faces_retained": floor.faces.len(), "engine_animation_tested": false,
    });
    println!("{}", serde_json::to_string_pretty(&proof)?);
    Ok(())
}
