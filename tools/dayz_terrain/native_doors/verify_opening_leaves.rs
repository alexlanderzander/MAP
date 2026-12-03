//! Verify named native opening leaves without assuming one bone or one animation per model.

use super::{
    animation_axes_match, directed_face, matching, point, positions, same, selection, sha,
    verify_physics_model, visible_leaf_with, word, Coord, COLLISION_LODS, MEMORY, ROADWAY,
};
use anyhow::{ensure, Context, Result};
use dayzmake_core::{
    odol::Odol,
    p3d::{LOD, P3D},
};
use dz_core::model_info::parse_odol_header;
use forest_core::odol::{self, Lod};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::Cursor,
    path::Path,
};

struct Leaf<'a> {
    name: &'a str,
    selection: &'a str,
    texture: &'a str,
    plan: &'a Value,
}

#[derive(Debug)]
pub(super) struct Rotation {
    pub angles: [f32; 2],
    pub axes: Vec<[f32; 6]>,
}

fn signature(name: &str, source: &str) -> Vec<u8> {
    let mut tag = vec![0; 4]; // ODOL v56 kind 0, rotation
    tag.extend_from_slice(name.as_bytes());
    tag.push(0);
    tag.extend_from_slice(source.as_bytes());
    tag.push(0);
    tag
}

pub(super) fn rotation_table(
    bytes: &[u8],
    classes: &[(&str, &str)],
    lod_count: usize,
    bone_count: usize,
) -> Result<Vec<Rotation>> {
    ensure!(
        !classes.is_empty()
            && classes.len() == bone_count
            && bone_count <= 32
            && (1..=64).contains(&lod_count),
        "Unexpected native opening skeleton count"
    );
    let first = signature(classes[0].0, classes[0].1);
    let mut starts = bytes
        .windows(first.len())
        .enumerate()
        .filter_map(|(i, part)| {
            (part == first
                && i >= 4
                && u32::from_le_bytes(bytes[i - 4..i].try_into().unwrap()) as usize
                    == classes.len())
            .then_some(i)
        });
    let start = starts.next().context("Native rotation table is missing")?;
    ensure!(
        starts.next().is_none(),
        "Native rotation table is ambiguous"
    );
    let mut input = &bytes[start..];
    let mut records = Vec::with_capacity(classes.len());
    for (name, source) in classes {
        let tag = signature(name, source);
        ensure!(
            input.starts_with(&tag),
            "Native rotation table disagrees with metadata"
        );
        input = input
            .get(tag.len() + 20..)
            .context("Short rotation record")?;
        let angles = [
            f32::from_bits(word(&mut input)?),
            f32::from_bits(word(&mut input)?),
        ];
        ensure!(
            angles.iter().all(|angle| angle.is_finite()),
            "Non-finite rotation angle"
        );
        records.push(Rotation {
            angles,
            axes: Vec::with_capacity(lod_count),
        });
    }

    ensure!(
        word(&mut input)? as usize == lod_count,
        "Wrong number of native rotation LOD blocks"
    );
    let mut links = Vec::with_capacity(lod_count);
    for _ in 0..lod_count {
        ensure!(
            word(&mut input)? as usize == bone_count,
            "Missing native opening bone in a LOD"
        );
        let mut per_lod = BTreeMap::new();
        for bone in 0..bone_count {
            ensure!(
                word(&mut input)? == 1,
                "Every leaf bone must have one dedicated rotation"
            );
            let animation = word(&mut input)? as usize;
            ensure!(
                animation < classes.len() && per_lod.insert(animation, bone).is_none(),
                "Duplicate or out-of-range native leaf-to-bone link"
            );
        }
        links.push(per_lod);
    }
    ensure!(
        links.iter().all(|lod| lod == &links[0]),
        "A LOD changed native opening bone links"
    );

    for per_lod in links {
        for (index, record) in records.iter_mut().enumerate() {
            ensure!(
                Some(&(word(&mut input)? as usize)) == per_lod.get(&index),
                "A compiled axis uses the wrong bone or does not animate"
            );
            let mut axis = [0.; 6];
            for value in &mut axis {
                *value = f32::from_bits(word(&mut input)?);
            }
            ensure!(
                axis.iter().all(|value| value.is_finite()),
                "Non-finite native hinge coordinates"
            );
            record.axes.push(axis);
        }
    }
    Ok(records)
}

fn text<'a>(value: &'a Value, field: &str) -> Result<&'a str> {
    let string = value[field]
        .as_str()
        .with_context(|| format!("Missing {field}"))?;
    ensure!(
        !string.is_empty() && string.len() <= 256 && string.bytes().all(|b| b.is_ascii_graphic()),
        "Invalid declaration value for {field}"
    );
    Ok(string)
}

fn declarations<'a>(value: &'a Value, plan: &'a Value) -> Result<Vec<Leaf<'a>>> {
    ensure!(
        value["format"] == "berlin-native-opening-leaves-1",
        "Unexpected leaf declaration format"
    );
    let rows = value["leaves"]
        .as_array()
        .context("Missing native leaf declarations")?;
    ensure!(
        (1..=32).contains(&rows.len()),
        "Invalid number of leaf declarations"
    );
    let mut names = BTreeSet::new();
    let mut selections = BTreeSet::new();
    let mut textures = BTreeSet::new();
    rows.iter()
        .map(|row| {
            let key = text(row, "planKey")?;
            let plan = if key == "$" { plan } else { &plan[key] };
            let leaf = Leaf {
                name: text(row, "animation")?,
                selection: text(row, "selection")?,
                texture: text(row, "texture")?,
                plan,
            };
            ensure!(
                names.insert(leaf.name.to_ascii_lowercase())
                    && selections.insert(leaf.selection.to_ascii_lowercase())
                    && textures.insert(leaf.texture.to_ascii_lowercase())
                    && plan["selection"] == leaf.selection
                    && plan["version"] == 1
                    && plan["proof"]["nativeAnimationTested"] == false
                    && plan["localAxisOrder"] == "east_north_up_m",
                "Missing or ambiguous opening leaf declaration"
            );
            Ok(leaf)
        })
        .collect()
}

fn class_body<'a>(source: &'a str, class: &str) -> Result<&'a str> {
    let name = format!("class {class}");
    let mut matches = source.match_indices(&name).filter_map(|(start, _)| {
        let rest = source[start + name.len()..].trim_start();
        rest.starts_with('{').then_some(rest)
    });
    let source = matches
        .next()
        .with_context(|| format!("Missing class {class}"))?;
    ensure!(matches.next().is_none(), "Repeated class {class}");
    let mut depth = 1;
    for (i, ch) in source.char_indices().skip(1) {
        match ch {
            '{' => depth += 1,
            '}' => depth -= 1,
            _ => {}
        }
        if depth == 0 {
            return Ok(&source[1..i]);
        }
    }
    anyhow::bail!("Unterminated class {class}")
}

fn slab_coords(plan: &Value) -> Result<Vec<Coord>> {
    let bottom = plan["bounds"][0].as_f64().context("Missing leaf base")? as f32;
    let top = plan["bounds"][1].as_f64().context("Missing leaf top")? as f32;
    let corners = plan["slabCornersHorizontal"]
        .as_array()
        .context("Missing leaf corners")?;
    ensure!(
        corners.len() == 4 && bottom.is_finite() && top.is_finite() && top > bottom,
        "Invalid planned slab dimensions"
    );
    corners
        .iter()
        .try_fold(Vec::with_capacity(8), |mut values, corner| {
            let e = corner[0].as_f64().context("Invalid leaf X")? as f32;
            let n = corner[1].as_f64().context("Invalid leaf Z")? as f32;
            ensure!(
                e.is_finite() && n.is_finite() && !values.contains(&[e, bottom, n]),
                "Duplicate or invalid leaf corner"
            );
            values.extend([[e, bottom, n], [e, top, n]]);
            Ok(values)
        })
}

type Faces = Vec<Vec<[u32; 3]>>;

fn source_selection(lod: &LOD, name: &str) -> Result<BTreeSet<usize>> {
    let mut tags = lod
        .taggs
        .iter()
        .filter(|tag| tag.name.eq_ignore_ascii_case(name));
    let tag = tags
        .next()
        .with_context(|| format!("Missing source selection {name}"))?;
    ensure!(
        tags.next().is_none() && tag.data.len() == lod.points.len() + lod.faces.len(),
        "Malformed or duplicate source selection {name}"
    );
    Ok(tag.data[..lod.points.len()]
        .iter()
        .enumerate()
        .filter_map(|(i, weight)| (*weight != 0).then_some(i))
        .collect())
}

fn source_component_faces(lod: &LOD, name: &str) -> Result<Faces> {
    let selected = source_selection(lod, name)?;
    let mut faces = Vec::new();
    for face in &lod.faces {
        if !face
            .vertices
            .iter()
            .all(|v| selected.contains(&(v.point_index as usize)))
        {
            continue;
        }
        let locations = face
            .vertices
            .iter()
            .map(|v| {
                let p = lod
                    .points
                    .get(v.point_index as usize)
                    .context("Invalid source physics vertex")?;
                Ok([p.coords.0, p.coords.1, p.coords.2])
            })
            .collect::<Result<Vec<_>>>()?;
        faces.push(directed_face(locations.into_iter(), false)?);
    }
    ensure!(!faces.is_empty(), "Empty source collision component {name}");
    faces.sort_unstable();
    Ok(faces)
}

fn component_names<'a>(names: impl Iterator<Item = &'a str>) -> Result<BTreeSet<String>> {
    let mut found = BTreeSet::new();
    for name in names {
        let name = name.to_ascii_lowercase();
        if name.starts_with("component") {
            ensure!(
                name["component".len()..].parse::<u32>().is_ok() && found.insert(name),
                "Ambiguous named collision component"
            );
        }
    }
    ensure!(!found.is_empty(), "Collision LOD has no named components");
    Ok(found)
}

fn verify_collision_lod(
    static_source: &LOD,
    source: &LOD,
    static_native: &Lod,
    compiled: &Lod,
    leaves: &[Leaf],
) -> Result<Vec<Value>> {
    let static_names = component_names(static_source.taggs.iter().map(|tag| tag.name.as_str()))?;
    let all_names = component_names(source.taggs.iter().map(|tag| tag.name.as_str()))?;
    let new_names: BTreeSet<_> = all_names.difference(&static_names).cloned().collect();
    ensure!(
        static_names.is_subset(&all_names)
            && new_names.len() == leaves.len()
            && component_names(compiled.selections.iter().map(|(name, _)| name.as_str()))?
                == all_names
            && component_names(
                static_native
                    .selections
                    .iter()
                    .map(|(name, _)| name.as_str())
            )? == static_names,
        "Original or moving named components changed"
    );
    for name in &all_names {
        let authored = source_component_faces(source, name)?;
        let native_faces = |lod: &Lod| -> Result<Faces> {
            let selected: BTreeSet<_> = selection(lod, name)?.into_iter().collect();
            let mut faces = lod
                .faces
                .iter()
                .filter(|face| face.iter().all(|i| selected.contains(i)))
                .map(|face| directed_face(positions(lod, face)?.into_iter(), true))
                .collect::<Result<Vec<_>>>()?;
            faces.sort_unstable();
            Ok(faces)
        };
        ensure!(
            native_faces(compiled)? == authored,
            "Native named component {name} differs from its source faces"
        );
        if static_names.contains(name) {
            ensure!(
                source_component_faces(static_source, name)? == authored
                    && native_faces(static_native)? == authored,
                "Original static named component {name} changed"
            );
        }
    }
    let mut claimed = BTreeSet::new();
    let mut used_native_vertices = BTreeSet::new();
    let mut rows = Vec::new();
    for leaf in leaves {
        let authored = source_selection(source, leaf.selection)?;
        let matches = new_names
            .iter()
            .map(|name| Ok((name, source_selection(source, name)?)))
            .collect::<Result<Vec<_>>>()?;
        let mut matches = matches.iter().filter(|(_, vertices)| *vertices == authored);
        let (component, _) = matches
            .next()
            .with_context(|| format!("Missing moving source component for {}", leaf.selection))?;
        let compiled_vertices = selection(compiled, leaf.selection)?;
        ensure!(
            matches.next().is_none()
                && authored.len() == 8
                && claimed.insert(component.as_str())
                && selection(compiled, component)? == compiled_vertices
                && compiled_vertices
                    .iter()
                    .all(|&i| used_native_vertices.insert(i))
                && matching(
                    &positions(compiled, &compiled_vertices)?,
                    &slab_coords(leaf.plan)?
                ),
            "Unmatched, shared or moved native collision for {}",
            leaf.selection
        );
        rows.push(json!({"selection": leaf.selection, "component": component, "vertices": compiled_vertices.len()}));
    }
    Ok(rows)
}

struct ProvenSource {
    baseline: P3D,
    animated: P3D,
    native_asset: String,
    visual_lods: Vec<f32>,
    manifest_sha: String,
    proof_sha: String,
}

fn verify_sources(
    plan_raw: &[u8],
    plan: &Value,
    leaves: &[Leaf],
    skeleton: &str,
    proof: &Path,
    manifest: &Path,
) -> Result<ProvenSource> {
    let proof_raw = fs::read(proof)?;
    let manifest_raw = fs::read(manifest)?;
    let proof_doc: Value = serde_json::from_slice(&proof_raw)?;
    let manifest_doc: Value = serde_json::from_slice(&manifest_raw)?;
    let first = leaves[0].plan;
    let name = text(first, "name")?;
    ensure!(
        name.starts_with("berlin_")
            && name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_'),
        "Unsafe opening artifact name"
    );
    let id = text(first, "id")?;
    let mut rows = manifest_doc["buildings"]
        .as_array()
        .context("Missing baseline manifest buildings")?
        .iter()
        .filter(|row| row["cityGmlId"] == id);
    let house = rows
        .next()
        .context("Opening building is missing in the baseline manifest")?;
    let tile = text(house, "tile")?.to_ascii_lowercase();
    ensure!(
        tile.len() == 13
            && tile.starts_with("lod2_")
            && tile.as_bytes()[8] == b'_'
            && tile[5..8]
                .bytes()
                .chain(tile[9..].bytes())
                .all(|b| b.is_ascii_digit()),
        "Invalid city tile"
    );
    let filename = format!("{name}.p3d");
    let native_asset = format!(r"riffy\berlinfull\models\city\{tile}\{filename}");
    let manifest_sha = sha(&manifest_raw);
    ensure!(
        rows.next().is_none()
            && house["file"] == format!("models/{filename}")
            && first["nativeModelPath"] == native_asset
            && manifest_doc["format"] == "berlin-city-direct-mlod-1"
            && proof_doc["source_only"] == true
            && proof_doc["roadway_unchanged"] == true
            && proof_doc["root_prefix"] == "riffy/berlinfull/models/city"
            && proof_doc["native_asset"] == native_asset
            && proof_doc["world_anchor"] == first["dayzXYZ"]
            && proof_doc["door_plan_sha256"] == sha(plan_raw)
            && proof_doc["model_manifest_sha256"] == manifest_sha
            && plan["modelManifestSha256"] == manifest_sha
            && proof_doc["base_geometry_sha256"] == first["baseGeometrySha256"]
            && manifest_doc["sourceGeometrySha256"] == first["baseGeometrySha256"]
            && proof_doc["base_mlod_sha256"] == house["sha256"],
        "Opening source, plan and baseline manifest are not bound to the same building"
    );
    for leaf in leaves {
        ensure!(
            [
                "id",
                "name",
                "nativeModelPath",
                "className",
                "dayzXYZ",
                "baseMlodSha256",
                "baseGeometrySha256"
            ]
            .iter()
            .all(|&field| !first[field].is_null() && first[field] == leaf.plan[field])
                && ["name", "nativeModelPath", "className", "dayzXYZ"]
                    .iter()
                    .all(|&field| first[field] == house[field])
                && first["baseMlodSha256"] == house["sha256"],
            "An opening leaf refers to a different model or position"
        );
    }
    let base = fs::read(
        manifest
            .parent()
            .context("Missing baseline directory")?
            .join("models")
            .join(&filename),
    )?;
    let addon = proof
        .parent()
        .context("Missing animation source directory")?
        .join("addon");
    let animated = fs::read(addon.join(&tile).join(&filename))?;
    let model_cfg = fs::read(addon.join(&tile).join("model.cfg"))?;
    let vehicle_cfg = fs::read(addon.join("config.cpp"))?;
    ensure!(
        house["sha256"] == sha(&base)
            && proof_doc["source_mlod_sha256"] == sha(&animated)
            && proof_doc["model_config_sha256"] == sha(&model_cfg)
            && proof_doc["vehicle_config_sha256"] == sha(&vehicle_cfg),
        "Opening source model or configuration changed"
    );
    let models = class_body(std::str::from_utf8(&model_cfg)?, "CfgModels")?;
    let model = class_body(models, name)?;
    ensure!(
        model.contains(&format!(r#"skeletonName = "{skeleton}";"#)),
        "Declared skeleton differs from the verified source"
    );
    let animations = class_body(model, "Animations")?;
    let doors = class_body(std::str::from_utf8(&vehicle_cfg)?, "Doors")?;
    for leaf in leaves {
        let config = class_body(animations, leaf.name)?;
        let action = class_body(doors, leaf.selection)?;
        for field in [
            r#"type = "rotation";"#.to_string(),
            format!(r#"source = "{}";"#, leaf.selection),
            format!(r#"selection = "{}";"#, leaf.selection),
            format!(r#"axis = "{}_axis";"#, leaf.selection),
        ] {
            ensure!(
                config.contains(&field),
                "Leaf source configuration disagrees with {field}"
            );
        }
        ensure!(
            action.contains(&format!(r#"component = "{}";"#, leaf.selection))
                && action.contains(&format!(r#"soundPos = "{}_action";"#, leaf.selection)),
            "Leaf vehicle-selection binding differs"
        );
    }
    let baseline = P3D::read(&mut base.as_slice()).map_err(|error| anyhow::anyhow!("{error}"))?;
    let source = P3D::read(&mut animated.as_slice()).map_err(|error| anyhow::anyhow!("{error}"))?;
    let visual_lods = baseline
        .lods
        .iter()
        .filter(|lod| lod.resolution < 1000.)
        .map(|lod| lod.resolution)
        .collect::<Vec<_>>();
    ensure!(
        !visual_lods.is_empty()
            && baseline.lods.len() == visual_lods.len() + COLLISION_LODS.len() + 1
            && source.lods.len() == baseline.lods.len() + 1
            && baseline.lods.iter().all(|old| source
                .lods
                .iter()
                .filter(|lod| lod.resolution == old.resolution)
                .count()
                == 1)
            && source
                .lods
                .iter()
                .filter(|lod| lod.resolution == MEMORY)
                .count()
                == 1,
        "Unexpected editable opening LOD inventory"
    );
    Ok(ProvenSource {
        baseline,
        animated: source,
        native_asset,
        visual_lods,
        manifest_sha,
        proof_sha: sha(&proof_raw),
    })
}

pub(super) fn verify(
    baseline_path: &Path,
    animated_path: &Path,
    plan_path: &Path,
    proof: &Path,
    manifest: &Path,
    declarations_path: &Path,
) -> Result<Value> {
    let plan_raw = fs::read(plan_path)?;
    let plan: Value = serde_json::from_slice(&plan_raw)?;
    let declared_raw = fs::read(declarations_path)?;
    let declared: Value = serde_json::from_slice(&declared_raw)?;
    let leaves = declarations(&declared, &plan)?;
    let skeleton = text(&declared, "skeleton")?;
    let source = verify_sources(&plan_raw, &plan, &leaves, skeleton, proof, manifest)?;
    let filename = source
        .native_asset
        .rsplit('\\')
        .next()
        .context("Missing opening filename")?;
    ensure!(
        baseline_path.file_name().and_then(|v| v.to_str()) == Some(filename)
            && animated_path.file_name().and_then(|v| v.to_str()) == Some(filename),
        "Baseline and animated files must preserve the declared native name"
    );
    let baseline = fs::read(baseline_path)?;
    let bytes = fs::read(animated_path)?;
    let original = parse_odol_header(&baseline).context("Missing baseline placement header")?;
    let header = parse_odol_header(&bytes).context("Missing animated placement header")?;
    let metadata = Odol::read(&mut Cursor::new(&bytes))?;
    ensure!(
        metadata.version == 56
            && metadata.property_class == "house"
            && metadata.skeleton_name.eq_ignore_ascii_case(skeleton)
            && metadata.bone_count as usize == leaves.len()
            && metadata.animations.len() == leaves.len()
            && metadata.lods.len() == source.visual_lods.len() + COLLISION_LODS.len() + 2
            && original.center == header.center,
        "The animated building, LODs, animation count or placement center differs"
    );
    let mut matched = Vec::new();
    for animation in &metadata.animations {
        let leaf = leaves
            .iter()
            .find(|leaf| {
                leaf.name.eq_ignore_ascii_case(&animation.name)
                    && leaf.selection == animation.source
            })
            .context("Unexpected compiled leaf animation")?;
        ensure!(
            animation.kind == 0
                && !matched
                    .iter()
                    .any(|other: &&Leaf| other.selection == leaf.selection),
            "Compiled leaf animation is not a unique rotation"
        );
        matched.push(leaf);
    }
    let native_classes = metadata
        .animations
        .iter()
        .map(|animation| (animation.name.as_str(), animation.source.as_str()))
        .collect::<Vec<_>>();
    let rotations = rotation_table(&bytes, &native_classes, metadata.lods.len(), leaves.len())?;
    let physical =
        |resolution| resolution == ROADWAY || COLLISION_LODS.iter().any(|&(_, r)| r == resolution);
    let base_lods = odol::read(&baseline, |_, r| physical(r))?;
    let lods = odol::read(&bytes, |_, r| {
        physical(r) || r == MEMORY || source.visual_lods.contains(&r)
    })?;
    verify_physics_model(&source.baseline, &base_lods)?;
    verify_physics_model(&source.animated, &lods)?;
    let base_lod = |resolution| {
        base_lods
            .iter()
            .find(|lod| lod.resolution == resolution)
            .context("Lost compiled baseline LOD")
    };
    let lod = |resolution| {
        lods.iter()
            .find(|lod| lod.resolution == resolution)
            .context("Lost compiled animated LOD")
    };
    let original_floor = base_lod(ROADWAY)?;
    let floor = lod(ROADWAY)?;
    ensure!(
        !floor.faces.is_empty()
            && original_floor.vertices == floor.vertices
            && original_floor.faces == floor.faces
            && original_floor.textures == floor.textures
            && original_floor.face_textures == floor.face_textures,
        "Native opening compilation changed the static Roadway"
    );
    let memory = lod(MEMORY)?;
    let mut memory_used = BTreeSet::new();
    let mut opened = Vec::new();
    for (leaf, rotation) in matched.iter().zip(rotations) {
        let plank = slab_coords(leaf.plan)?;
        let hinge = [
            point(&leaf.plan["hinge"][0])?,
            point(&leaf.plan["hinge"][1])?,
        ];
        let planned_angle = leaf.plan["openRadians"]
            .as_f64()
            .context("Missing source leaf angle")? as f32;
        ensure!(
            planned_angle.is_finite()
                && planned_angle.abs() > 0.
                && planned_angle.abs() <= std::f32::consts::PI
                && rotation.angles[0] == 0.
                && (rotation.angles[1] - planned_angle).abs() <= 1e-5
                && animation_axes_match(&rotation.axes, hinge[0]),
            "Native leaf rotation angle or hinge differs for {}",
            leaf.selection
        );
        let axis = selection(memory, &format!("{}_axis", leaf.selection))?;
        let sound = selection(memory, &format!("{}_action", leaf.selection))?;
        let widget = selection(memory, leaf.selection)?;
        ensure!(
            axis.len() == 2
                && sound.len() == 1
                && widget.len() == 1
                && axis
                    .iter()
                    .chain(&sound)
                    .chain(&widget)
                    .all(|&i| memory_used.insert(i))
                && matching(&positions(memory, &axis)?, &hinge)
                && same(positions(memory, &sound)?[0], point(&leaf.plan["sound"])?)
                && same(positions(memory, &widget)?[0], point(&leaf.plan["widget"])?),
            "Native Memory hinge, action or sound differs for {}",
            leaf.selection
        );
        let visible = source
            .visual_lods
            .iter()
            .map(|&r| {
                Ok((
                    r.to_string(),
                    json!(visible_leaf_with(
                        lod(r)?,
                        &plank,
                        leaf.selection,
                        leaf.texture
                    )?),
                ))
            })
            .collect::<Result<serde_json::Map<String, Value>>>()?;
        opened.push(json!({"animation": leaf.name, "selection": leaf.selection, "angles_radians": rotation.angles,
            "rotation_lod_axes": rotation.axes, "axis": positions(memory, &axis)?, "sound": positions(memory, &sound)?,
            "widget": positions(memory, &widget)?, "visual_faces_by_resolution": visible}));
    }
    let mut collision_lods = Vec::new();
    for (name, res) in COLLISION_LODS {
        let old_source = source
            .baseline
            .lods
            .iter()
            .find(|l| l.resolution == res)
            .context("Missing baseline source collision LOD")?;
        let animated_source = source
            .animated
            .lods
            .iter()
            .find(|l| l.resolution == res)
            .context("Missing animated source collision LOD")?;
        collision_lods.push(json!({"lod": name, "leaves": verify_collision_lod(
            old_source, animated_source, base_lod(res)?, lod(res)?, &leaves)?}));
    }
    Ok(json!({
        "format": "riffy-berlin-native-opening-leaves-readback-1", "version": metadata.version,
        "native_asset": source.native_asset, "native_model_sha256": sha(&bytes), "baseline_odol_sha256": sha(&baseline),
        "base_model_manifest_sha256": source.manifest_sha, "door_source_proof_sha256": source.proof_sha,
        "leaf_declarations_sha256": sha(&declared_raw), "center": header.center, "skeleton": metadata.skeleton_name,
        "animations": opened, "collision_lods": collision_lods, "baseline_roadway_faces_retained": floor.faces.len(),
        "engine_animation_tested": false,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture(classes: &[(&str, &str)], axis_bones: &[u32], reverse_second_lod: bool) -> Vec<u8> {
        let mut bytes = (classes.len() as u32).to_le_bytes().to_vec();
        for (i, (name, source)) in classes.iter().enumerate() {
            bytes.extend(signature(name, source));
            bytes.extend([0; 20]);
            bytes.extend(0f32.to_le_bytes());
            bytes.extend((1.5 - i as f32 / 10.).to_le_bytes());
        }
        bytes.extend(2u32.to_le_bytes());
        for lod in 0..2 {
            bytes.extend((classes.len() as u32).to_le_bytes());
            for i in 0..classes.len() {
                bytes.extend(1u32.to_le_bytes());
                let index = if lod == 1 && reverse_second_lod {
                    classes.len() - 1 - i
                } else {
                    i
                };
                bytes.extend((index as u32).to_le_bytes());
            }
        }
        for _ in 0..2 {
            for (i, bone) in axis_bones.iter().enumerate() {
                bytes.extend(bone.to_le_bytes());
                for value in [i as f32, 0., 0., 0., 1., 0.] {
                    bytes.extend(value.to_le_bytes());
                }
            }
        }
        bytes
    }

    const TWO: &[(&str, &str)] = &[("Entrance", "front"), ("Shutter", "shutter_l")];

    #[test]
    fn accepts_distinct_two_leaf_tables_and_axes() {
        let result = rotation_table(&fixture(TWO, &[0, 1], false), TWO, 2, 2).unwrap();
        assert_eq!(result[0].angles, [0., 1.5]);
        assert_eq!(result[1].angles, [0., 1.4]);
        assert_eq!(result[0].axes, vec![[0., 0., 0., 0., 1., 0.]; 2]);
        assert_eq!(result[1].axes, vec![[1., 0., 0., 0., 1., 0.]; 2]);
    }

    #[test]
    fn rejects_missing_or_cross_bound_leaf() {
        assert!(rotation_table(&fixture(&TWO[..1], &[0], false), TWO, 2, 2).is_err());
        assert!(rotation_table(&fixture(TWO, &[0], false), TWO, 2, 2).is_err());
        assert!(rotation_table(&fixture(TWO, &[0, 0], false), TWO, 2, 2).is_err());
        assert!(rotation_table(&fixture(TWO, &[0, 1], true), TWO, 2, 2).is_err());
    }

    #[test]
    #[ignore = "requires the locally installed stock House_1W03.p3d"]
    fn reads_three_leaves_from_installed_native_house() {
        let path = std::env::var_os("BERLIN_ODOL_TEST_STOCK_HOUSE").unwrap();
        let bytes = fs::read(path).unwrap();
        let native = Odol::read(&mut Cursor::new(&bytes)).unwrap();
        assert_eq!(native.bone_count, 3);
        assert_eq!(native.animations.len(), 3);
        let names = native
            .animations
            .iter()
            .map(|animation| (animation.name.as_str(), animation.source.as_str()))
            .collect::<Vec<_>>();
        let rotations = rotation_table(&bytes, &names, native.lods.len(), 3).unwrap();
        assert_eq!(rotations.len(), 3);
        assert_eq!(rotations[0].axes.len(), native.lods.len());
        assert!(rotations[0].angles[1] < 0. && rotations[1].angles[1] > 0.);
        assert_ne!(rotations[0].axes[0][..3], rotations[1].axes[0][..3]);
    }

    fn fixture_collision(source: &LOD) -> Lod {
        Lod {
            resolution: source.resolution,
            vertices: source
                .points
                .iter()
                .map(|p| [p.coords.0, p.coords.1, p.coords.2])
                .collect(),
            faces: source
                .faces
                .iter()
                .map(|face| {
                    face.vertices
                        .iter()
                        .rev()
                        .map(|p| p.point_index as u16)
                        .collect()
                })
                .collect(),
            selections: source
                .taggs
                .iter()
                .filter(|tag| tag.is_selection())
                .map(|tag| {
                    (
                        tag.name.clone(),
                        source_selection(source, &tag.name)
                            .unwrap()
                            .into_iter()
                            .map(|index| index as u16)
                            .collect(),
                    )
                })
                .collect(),
            ..Lod::default()
        }
    }

    #[test]
    #[ignore = "requires the real compact two-leaf source MLODs and their plans"]
    fn checks_two_named_collision_leaves_and_rejects_missing_or_aliased_leaf() {
        let path_variable = |name| std::env::var_os(name).unwrap();
        let load = |name| fs::read(path_variable(name)).unwrap();
        let plan: Value = serde_json::from_slice(&load("BERLIN_ODOL_TEST_COMPACT_PLAN")).unwrap();
        let declared: Value =
            serde_json::from_slice(&load("BERLIN_ODOL_TEST_COMPACT_LEAVES")).unwrap();
        let leaves = declarations(&declared, &plan).unwrap();
        assert_eq!(leaves.len(), 2);
        let baseline =
            P3D::read(&mut load("BERLIN_ODOL_TEST_COMPACT_BASELINE_MLOD").as_slice()).unwrap();
        let animated =
            P3D::read(&mut load("BERLIN_ODOL_TEST_COMPACT_ANIMATED_MLOD").as_slice()).unwrap();
        for (_, resolution) in COLLISION_LODS {
            let old = baseline
                .lods
                .iter()
                .find(|lod| lod.resolution == resolution)
                .unwrap();
            let new = animated
                .lods
                .iter()
                .find(|lod| lod.resolution == resolution)
                .unwrap();
            let old_native = fixture_collision(old);
            let mut native = fixture_collision(new);
            let result = verify_collision_lod(old, new, &old_native, &native, &leaves).unwrap();
            assert_ne!(result[0]["component"], result[1]["component"]);
            let first = selection(&native, leaves[0].selection).unwrap();
            let second = native
                .selections
                .iter_mut()
                .find(|(name, _)| name == leaves[1].selection)
                .unwrap();
            second.1 = first;
            assert!(verify_collision_lod(old, new, &old_native, &native, &leaves).is_err());
            native
                .selections
                .retain(|(name, _)| name != leaves[1].selection);
            assert!(verify_collision_lod(old, new, &old_native, &native, &leaves).is_err());
        }
    }
}
