mod mesh;

use anyhow::{Context, Result, bail, ensure};
use dayzmake_core::p3d::{Face, LOD, P3D, Point, Vertex};
use mesh::{FIRE, GEOMETRY, Mesh, Position, ROADWAY, VIEW};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    env,
    fs::{self, File},
    io::{BufReader, BufWriter, Write},
    path::{Path, PathBuf},
};

const ROADWAY_TEXTURE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
const PLINTH_TEXTURE: &str = "#(argb,8,8,3)color(0.420,0.400,0.380,1.000,co)";
const SOURCE_AXES: &str = "x_east_y_north_z_up_metres";
const ORIGIN: [f64; 2] = [368_000., 5_796_000.];

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Tile {
    crs: String,
    vertical_crs: String,
    axes: String,
    attribution: String,
    license: String,
    buildings: Vec<Building>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Building {
    name: String,
    tile: String,
    city_gml_id: String,
    class_name: String,
    native_model_path: String,
    origin_utm: [f64; 3],
    #[serde(rename = "dayzXYZ")]
    dayz_xyz: [f64; 3],
    visual_surfaces: Vec<ColoredMesh>,
    #[serde(default)]
    visual_lod_policy: VisualLodPolicy,
    roadway: Option<Roadway>,
    collision_bottom: f32,
    collision_top: f32,
    collision_components: Vec<Vec<[f32; 2]>>,
    collision_limits: Option<Vec<[f32; 2]>>,
    #[serde(default)]
    roof_collision_slabs: Vec<RoofCollisionSlab>,
    #[serde(default)]
    floor_collision_slabs: Vec<RoofCollisionSlab>,
    #[serde(default)]
    wall_collision_slabs: Vec<WallCollisionSlab>,
    interior: Value,
}

/// Opt-in policy; legacy city exports retain their previous behavior.
#[derive(Default, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct VisualLodPolicy {
    #[serde(default)]
    explicit_foundation: bool,
    #[serde(default)]
    merge_near_coplanar: bool,
}

#[derive(Deserialize)]
struct RoofCollisionSlab {
    top: [Position; 3],
    thickness: f32,
}

#[derive(Deserialize)]
struct WallCollisionSlab {
    front: [Position; 3],
    inward: [f32; 2],
    thickness: f32,
}

#[derive(Deserialize)]
struct RawMesh {
    vertices: Vec<Position>,
    faces: Vec<Vec<usize>>,
}

impl RawMesh {
    fn mesh(self) -> Result<Mesh> {
        Mesh::from_source(self.vertices, self.faces)
    }

    fn visual_mesh(mut self) -> Result<(Mesh, Vec<usize>)> {
        let mut omitted = Vec::new();
        let mut number = 0;
        let vertices = &self.vertices;
        self.faces.retain(|face| {
            let collapsed = zero_area_visual_triangle(vertices, face);
            if collapsed {
                omitted.push(number);
            }
            number += 1;
            !collapsed
        });
        Ok((Mesh::from_source(self.vertices, self.faces)?, omitted))
    }
}

/// Both resolution LODs use the identical deterministic coplanar merge.
fn shared_visual_mesh(mesh: &Mesh, merge_near: bool, keep_far: bool) -> Option<Mesh> {
    (merge_near || keep_far).then(|| mesh.coalesce_planar_pairs())
}

/// Drop unreferenced resolution points left by exact face removal/merging.
/// No welding: distinct points, UVs, winding, normals and material seams stay intact.
/// Run before #SharpEdges# or animation selections introduce point-indexed tags.
fn compact_visual_points(lod: &mut LOD) -> Result<usize> {
    ensure!(lod.taggs.is_empty() && lod.resolution < 1000.,
            "Point compaction is restricted to untagged resolution LODs");
    let mut used = vec![false; lod.points.len()];
    for vertex in lod.faces.iter().flat_map(|face| &face.vertices) {
        *used.get_mut(vertex.point_index as usize)
            .context("Invalid resolution vertex index")? = true;
    }
    let removed = used.iter().filter(|&&keep| !keep).count();
    if removed == 0 {
        return Ok(0);
    }
    let mut remap = vec![0u32; used.len()];
    let mut points = Vec::with_capacity(used.len() - removed);
    for (index, point) in std::mem::take(&mut lod.points).into_iter().enumerate() {
        if used[index] {
            remap[index] = points.len() as u32;
            points.push(point);
        }
    }
    for vertex in lod.faces.iter_mut().flat_map(|face| &mut face.vertices) {
        vertex.point_index = remap[vertex.point_index as usize];
    }
    lod.points = points;
    Ok(removed)
}

fn zero_area_visual_triangle(vertices: &[Position], face: &[usize]) -> bool {
    let &[a, b, c] = face else {
        return false;
    };
    if a == b || a == c || b == c {
        return false;
    }
    let (Some(a), Some(b), Some(c)) = (vertices.get(a), vertices.get(b), vertices.get(c)) else {
        return false;
    };
    mesh::zero_area_triangle(*a, *b, *c)
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct OmittedVisualFace {
    source_surface_index: usize,
    source_face_index: usize,
}

struct ModelAdjustments {
    collision: mesh::CollisionChanges,
    omitted_visual_faces: Vec<OmittedVisualFace>,
    near_merged_faces: usize,
    far_omitted_surfaces: usize,
    far_omitted_source_faces: usize,
    automatic_plinth_faces: usize,
    near_unused_points_removed: usize,
    far_unused_points_removed: usize,
}

#[derive(Deserialize)]
struct ColoredMesh {
    #[serde(default)]
    kind: Option<String>,
    #[serde(default, rename = "tileFacade")]
    tile_facade: bool,
    #[serde(default, rename = "doorPart")]
    door_part: bool,
    #[serde(default, rename = "facadeNormal")]
    facade_normal: bool,
    #[serde(default, rename = "finishNormal")]
    finish_normal: bool,
    #[serde(default, rename = "omitInFarLod")]
    omit_in_far_lod: bool,
    #[serde(rename = "detailFinish")]
    finish: Option<String>,
    #[serde(rename = "roofBoundsLocal")]
    roof_bounds: Option<[f32; 4]>,
    color: [f32; 4],
    #[serde(flatten)]
    raw: RawMesh,
}

#[derive(Deserialize)]
struct Roadway {
    surface: String,
    #[serde(flatten)]
    raw: RawMesh,
}

fn texture(color: [f32; 4]) -> Result<String> {
    ensure!(
        color.iter().all(|c| (0. ..=1.).contains(c)),
        "Invalid visual color"
    );
    let [r, g, b, a] = color;
    Ok(format!(
        "#(argb,8,8,3)color({r:.3},{g:.3},{b:.3},{a:.3},co)"
    ))
}

impl Building {
    fn verify_identity(&self) -> Result<()> {
        let tile = self
            .tile
            .strip_prefix("LoD2_")
            .context("Missing LoD2 tile identity")?;
        let (east, north) = tile.split_once('_').context("Invalid LoD2 tile")?;
        let portable = |value: &str| {
            value
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
        };
        ensure!(
            east.len() == 3
                && north.len() == 4
                && east
                    .bytes()
                    .chain(north.bytes())
                    .all(|c| c.is_ascii_digit())
                && self.name.starts_with("berlin_")
                && (8..=63).contains(&self.name.len())
                && portable(&self.name),
            "Unsafe city model identity"
        );
        ensure!(
            self.class_name == format!("Land_{}", self.name)
                && self.native_model_path
                    == format!(
                        r"riffy\berlinfull\models\city\lod2_{tile}\{}.p3d",
                        self.name
                    ),
            "Native asset and class names differ from the city placement"
        );
        let [e, n, h] = self.origin_utm;
        let [x, y, z] = self.dayz_xyz;
        ensure!(
            (0. ..49_152.).contains(&x)
                && (0. ..49_152.).contains(&z)
                && (e - ORIGIN[0] - x).abs() <= 0.00015
                && (n - ORIGIN[1] - z).abs() <= 0.00015
                && (h - y).abs() <= 0.00015,
            "Model placement is outside its measured Berlin origin"
        );
        Ok(())
    }

    fn build(&mut self) -> Result<(P3D, ModelAdjustments)> {
        let mut visual = LOD::new(1.);
        let mut far_source = LOD::new(3.);
        let mut exact_pairs = 0;
        let mut near_merged_faces = 0;
        let mut far_omitted_surfaces = 0;
        let mut far_omitted_source_faces = 0;
        let mut automatic_plinth_faces = 0;
        let mut omitted_visual_faces = Vec::new();
        if self.visual_lod_policy.explicit_foundation {
            ensure!(self.roadway.is_some() && !self.floor_collision_slabs.is_empty(),
                    "Explicit foundation needs physical floor slabs and Roadway");
        }
        let far_candidate = self
            .visual_surfaces
            .iter()
            .map(|mesh| mesh.raw.faces.len())
            .sum::<usize>()
            >= 32;
        for (i, surface) in std::mem::take(&mut self.visual_surfaces)
            .into_iter()
            .enumerate()
        {
            let roof_uv = surface.kind.as_deref() == Some("roof_original");
            // Explicit horizontal wooden rails/transoms only; legacy city mapping is unchanged.
            let transom_uv = surface.finish.as_deref() == Some("wood")
                && matches!(surface.kind.as_deref(), Some("transom" | "shop_transom" | "window_sash_rail" | "courtyard_sash_rail"));
            ensure!(!roof_uv || (surface.finish.as_deref() == Some("rug")
                    && surface.roof_bounds.is_none()),
                    "Procedural roof surface must use its tiled roof finish");
            let stem = self.native_model_path.trim_end_matches(".p3d");
            let material = if let Some(key) = &surface.finish {
                ensure!(matches!(key.as_str(), "wood"|"parquet"|"stone"|"paint"|"glass"|"metal"|"tile"|"fabric"|"rug"),
                        "Unknown mapped building finish {key}");
                let group = if surface.door_part { "door" } else { "finish" };
                format!("{stem}_{group}_{key}_co.paa")
            } else if surface.tile_facade {
                format!("{}_co.paa", self.native_model_path.trim_end_matches(".p3d"))
            } else if surface.roof_bounds.is_some() {
                format!("{}_roof_co.paa", self.native_model_path.trim_end_matches(".p3d"))
            } else {
                texture(surface.color)?
            };
            let (mesh, omitted) = surface
                .raw
                .visual_mesh()
                .with_context(|| format!("Visual surface {i}"))?;
            omitted_visual_faces.extend(omitted.into_iter().map(|source_face_index| {
                OmittedVisualFace {
                    source_surface_index: i,
                    source_face_index,
                }
            }));
            // Bind a DayZ-native NOHQ RVMAT to every independently
            // generated finish. GLB metallic/roughness maps do not automatically
            // become DayZ materials, so each finish needs an explicit shader.
            let shader = match (surface.facade_normal, surface.finish_normal) {
                (true, false) => {
                    ensure!(surface.tile_facade && surface.finish.is_none(),
                            "Facade normal map on a non-facade surface");
                    format!("{stem}_facade.rvmat")
                },
                (false, true) => {
                    ensure!(!surface.tile_facade && !surface.door_part,
                            "Finish normal must refer to a static native finish");
                    let key = surface.finish.as_deref().context("Mapped normal lacks a finish")?;
                    ensure!(matches!(key, "wood"|"parquet"|"stone"|"paint"|"glass"|"metal"|"tile"|"fabric"|"rug"),
                            "Mapped normal finish not supported");
                    format!("{stem}_finish_{key}_facade.rvmat")
                },
                (false, false) => String::new(),
                (true, true) => bail!("A face cannot use two normal-map shaders"),
            };
            // Exact coplanar quad merging preserves the boundary, plane and
            // planar material UV mapping; never decimate the measured shell.
            let merge_near = self.visual_lod_policy.merge_near_coplanar;
            let keep_far = far_candidate && !surface.omit_in_far_lod;
            // Reuse the merged geometry rather than repeating the same
            // adjacency analysis for every surface present in both LODs.
            let shared = shared_visual_mesh(&mesh, merge_near, keep_far);
            if merge_near {
                let merged = shared.as_ref().context("Missing shared near mesh")?;
                near_merged_faces += mesh.faces.len() - merged.faces.len();
                merged.append_mapped_with_finish_uv(&mut visual, &material, false, surface.roof_bounds, &shader, roof_uv, transom_uv)?;
            } else {
                mesh.append_mapped_with_finish_uv(&mut visual, &material, false, surface.roof_bounds, &shader, roof_uv, transom_uv)?;
            }
            ensure!(!surface.omit_in_far_lod || (!surface.door_part
                    && self.visual_lod_policy.merge_near_coplanar),
                    "Far-only omission must be explicit, never a moving door");
            if far_candidate {
                if surface.omit_in_far_lod {
                    far_omitted_surfaces += 1;
                    far_omitted_source_faces += mesh.faces.len();
                } else {
                    let coarse = shared.as_ref().context("Missing shared far mesh")?;
                    exact_pairs += mesh.faces.len() - coarse.faces.len();
                    coarse.append_mapped_with_finish_uv(&mut far_source, &material, false, surface.roof_bounds, &shader, roof_uv, transom_uv)?;
                }
            }
        }
        ensure!(
            !visual.faces.is_empty(),
            "Missing visible building surfaces"
        );
        // Foundation plinth: the footprint extruded 2.5 m below the lowest wall edge, so a
        // building on uneven ground never shows a gap or floats. Visual only; collision unchanged.
        const PLINTH_DEPTH: f32 = 2.5;
        // A finished house has explicit floors; extruding each furniture
        // collider beneath the building is not a valid terrain foundation.
        if !self.visual_lod_policy.explicit_foundation
            && std::env::var_os("BERLIN_NO_PLINTH").is_none()
            && !self.collision_components.is_empty() {
            let plinth_limits =
                vec![[self.collision_bottom - PLINTH_DEPTH, self.collision_bottom + 0.02]; self.collision_components.len()];
            if let Ok(parts) = mesh::collision_parts(&self.collision_components, &plinth_limits) {
                for solid in &parts.solids {
                    automatic_plinth_faces += solid.faces.len();
                    solid.append(&mut visual, PLINTH_TEXTURE, false)?;
                }
            }
        }
        // Only the explicit optimized policy opts in. Keep legacy city exports
        // byte-compatible and never compact collision/roadway selections.
        let (mut near_unused_points_removed, far_unused_points_removed) =
            if self.visual_lod_policy.merge_near_coplanar {
                (compact_visual_points(&mut visual)?, compact_visual_points(&mut far_source)?)
            } else {
                (0, 0)
            };
        // Inner faces: duplicate every near-LOD face with reversed winding, so the walls are not
        // see-through from inside. Skipped when the model would exceed the native LOD capacity.
        if std::env::var_os("BERLIN_SINGLE_SIDED").is_none()
            && visual.faces.len() * 2 <= u16::MAX as usize
            && visual.points.len() * 2 <= u16::MAX as usize
        {
            near_unused_points_removed *= 2; // avoided orphan points on both sides
            let point_count = visual.points.len();
            for i in 0..point_count {
                let mut copy = Point::new();
                copy.coords = visual.points[i].coords;
                copy.flags = visual.points[i].flags;
                visual.points.push(copy);
            }
            let mut inward = Vec::with_capacity(visual.faces.len());
            let mut flipped = Vec::with_capacity(visual.faces.len());
            for face in &visual.faces {
                let mut back = Face::new();
                back.flags = face.flags;
                back.texture = face.texture.clone();
                back.material = face.material.clone();
                // the back face points the opposite way: negate the outward face normal
                let (x, y, z) = visual.face_normals[face.vertices[0].normal_index as usize];
                let normal_index = (visual.face_normals.len() + flipped.len()) as u32;
                flipped.push((-x, -y, -z));
                for vertex in face.vertices.iter().rev() {
                    let mut v = Vertex::new();
                    v.point_index = vertex.point_index + point_count as u32;
                    v.normal_index = normal_index;
                    v.uv = vertex.uv;
                    back.vertices.push(v);
                }
                inward.push(back);
            }
            visual.face_normals.extend(flipped);
            visual.faces.extend(inward);
        }
        ensure!(
            visual.faces.len() <= u16::MAX as usize && visual.points.len() <= u16::MAX as usize,
            "Building with plinth and inner faces exceeds native LOD capacity"
        );
        ensure!(
            visual.faces.len() <= u16::MAX as usize && visual.points.len() <= u16::MAX as usize,
            "Building exterior exceeds native LOD capacity"
        );
        let range = [self.collision_bottom, self.collision_top];
        let limits = self
            .collision_limits
            .take()
            .unwrap_or_else(|| vec![range; self.collision_components.len()]);
        ensure!(
            limits.len() == self.collision_components.len()
                && (!limits.is_empty() || !self.roof_collision_slabs.is_empty()
                    || !self.floor_collision_slabs.is_empty() || !self.wall_collision_slabs.is_empty()),
            "Collision limits do not match the convex component list"
        );
        ensure!(
            limits
                .iter()
                .all(|[low, high]| *low >= range[0] - 0.00015 && *high <= range[1] + 0.00015),
            "Collision geometry exceeds the surveyed shell height"
        );
        let mesh::CollisionParts {
            solids: mut components,
            changes,
        } = mesh::collision_parts(&self.collision_components, &limits)?;
        for (index, slab) in self.roof_collision_slabs.iter().chain(self.floor_collision_slabs.iter()).enumerate() {
            ensure!(
                slab.top.iter().all(|point| point[2] <= range[1] + 0.00015
                    && point[2] - slab.thickness >= range[0] - 0.00015),
                "Roof collision exceeds the surveyed shell height"
            );
            components.push(
                mesh::sloped_roof_slab(slab.top, slab.thickness)
                    .with_context(|| format!("Roof collision slab {index}"))?,
            );
        }
        for (index, slab) in self.wall_collision_slabs.iter().enumerate() {
            ensure!(slab.front.iter().all(|p| p[2] >= range[0] - 0.00015
                    && p[2] <= range[1] + 0.00015),
                    "Wall collision wedge exceeds surveyed shell height");
            components.push(mesh::extruded_wall_triangle(slab.front, slab.inward, slab.thickness)
                            .with_context(|| format!("Wall collision wedge {index}"))?);
        }
        let selection_weights: usize = components
            .iter()
            .map(|mesh| mesh.points.len() + mesh.faces.len())
            .sum();
        ensure!(
            selection_weights <= u16::MAX as usize
                && selection_weights.saturating_mul(components.len()) <= 8 * 1024 * 1024,
            "Building collision exceeds the per-model selection capacity"
        );
        let mut p3d = P3D::new(0x101);
        let add_far = if self.visual_lod_policy.merge_near_coplanar {
            far_candidate && !far_source.faces.is_empty()
                && far_source.faces.len() < visual.faces.len()
        } else {
            exact_pairs >= 8 && exact_pairs * 5 >= visual.faces.len()
        };
        p3d.lods.push(visual);
        if add_far {
            p3d.lods.push(far_source);
        }
        p3d.lods.push(mesh::collision(GEOMETRY, &components)?);
        if let Some(roadway) = self.roadway.take() {
            ensure!(
                roadway.surface.eq_ignore_ascii_case(ROADWAY_TEXTURE),
                "Unexpected native Roadway material"
            );
            let mut lod = LOD::new(ROADWAY);
            roadway
                .raw
                .mesh()
                .and_then(|mesh| mesh.append(&mut lod, ROADWAY_TEXTURE, true))
                .context("Roadway mesh")?;
            ensure!(!lod.faces.is_empty(), "Building Roadway is empty");
            p3d.lods.push(lod);
        }
        p3d.lods.push(mesh::collision(VIEW, &components)?);
        p3d.lods.push(mesh::collision(FIRE, &components)?);
        p3d.lods.iter_mut().for_each(mesh::flat_shading);
        Ok((
            p3d,
            ModelAdjustments {
                collision: changes,
                omitted_visual_faces,
                near_merged_faces,
                far_omitted_surfaces,
                far_omitted_source_faces,
                automatic_plinth_faces,
                near_unused_points_removed,
                far_unused_points_removed,
            },
        ))
    }
}

fn model(path: &Path) -> Result<P3D> {
    P3D::read(&mut File::open(path)?).map_err(|error| anyhow::anyhow!("{error}"))
}

fn geometry_mass(lod: &LOD) -> Result<f64> {
    let mass = lod
        .taggs
        .iter()
        .find(|tag| tag.name == "#Mass#")
        .context("Geometry mass is absent")?;
    ensure!(
        mass.data.len() == lod.points.len() * 4,
        "Invalid Geometry mass data"
    );
    let total: f64 = mass
        .data
        .chunks_exact(4)
        .map(|bytes| f64::from(f32::from_le_bytes(bytes.try_into().unwrap())))
        .sum();
    ensure!(
        (total - 1000.).abs() < 0.1,
        "Static geometry mass differs from the Blender fixture"
    );
    Ok(total)
}

fn component_faces(lod: &LOD) -> Result<BTreeMap<&str, Vec<mesh::FaceSignature>>> {
    let mut result = BTreeMap::new();
    for tag in lod
        .taggs
        .iter()
        .filter(|tag| tag.name.starts_with("component"))
    {
        ensure!(
            tag.data.len() == lod.points.len() + lod.faces.len(),
            "Invalid selection weights"
        );
        let mut selected = Vec::new();
        for face in &lod.faces {
            if face
                .vertices
                .iter()
                .all(|vertex| tag.data[vertex.point_index as usize] != 0)
            {
                selected.push(mesh::face_signature(lod, face)?);
            }
        }
        selected.sort_unstable();
        ensure!(
            !selected.is_empty() && result.insert(tag.name.as_str(), selected).is_none(),
            "Missing or duplicate collision component"
        );
    }
    Ok(result)
}

fn check_core_lods(reference: &P3D, generated: &P3D) -> Result<()> {
    let required = |r: f32| r != 3.;
    ensure!(
        reference
            .lods
            .iter()
            .filter(|lod| required(lod.resolution))
            .count()
            == generated
                .lods
                .iter()
                .filter(|lod| required(lod.resolution))
                .count(),
        "The number of core model LODs differs"
    );
    for old in reference.lods.iter().filter(|lod| required(lod.resolution)) {
        let new = generated
            .lods
            .iter()
            .find(|lod| lod.resolution == old.resolution)
            .with_context(|| format!("Missing {} LOD", old.name()))?;
        ensure!(
            old.points.len() == new.points.len()
                && mesh::signatures(old)? == mesh::signatures(new)?,
            "{} differs in oriented faces, coordinates, or material",
            old.name()
        );
        ensure!(
            old.properties() == new.properties()
                && mesh::sharp_signatures(old)? == mesh::sharp_signatures(new)?,
            "{} property differences",
            old.name()
        );
        let a = component_faces(old)?;
        let b = component_faces(new)?;
        if !a.is_empty() || !b.is_empty() {
            ensure!(a == b, "{} grouped collision differs", old.name());
        }
        if old.resolution == GEOMETRY {
            geometry_mass(old)?;
            geometry_mass(new)?;
        }
    }
    Ok(())
}

fn check_readback(original: &P3D, reread: &P3D) -> Result<()> {
    ensure!(
        original.version == reread.version && original.lods.len() == reread.lods.len(),
        "MLOD readback lost a LOD"
    );
    for (source, output) in original.lods.iter().zip(&reread.lods) {
        let points_match = source
            .points
            .iter()
            .map(|p| (p.coords, p.flags))
            .eq(output.points.iter().map(|p| (p.coords, p.flags)));
        ensure!(
            source.resolution == output.resolution
                && source.taggs == output.taggs
                && points_match
                && source.face_normals == output.face_normals
                && source.faces.len() == output.faces.len(),
            "MLOD readback changed tags or coordinates"
        );
        for (face, loaded) in source.faces.iter().zip(&output.faces) {
            ensure!(
                face.texture == loaded.texture
                    && face.material == loaded.material
                    && face.flags == loaded.flags
                    && face.vertices.len() == loaded.vertices.len()
                    && face
                        .vertices
                        .iter()
                        .zip(&loaded.vertices)
                        .all(|(a, b)| a.point_index == b.point_index
                            && a.normal_index == b.normal_index
                            && a.uv == b.uv),
                "MLOD readback changed face definition"
            );
        }
        if output.resolution == GEOMETRY {
            geometry_mass(output)?;
        }
    }
    Ok(())
}

fn lod_statistics(p3d: &P3D) -> Value {
    Value::Object(
        p3d.lods
            .iter()
            .map(|lod| {
                (
                    lod.name(),
                    json!({"vertices": lod.points.len(), "faces": lod.faces.len(),
                                "components": lod.selections().len()}),
                )
            })
            .collect(),
    )
}

fn file_sha(path: &Path) -> Result<String> {
    let mut hash = Sha256::new();
    std::io::copy(&mut File::open(path)?, &mut hash)?;
    Ok(format!("{:x}", hash.finalize()))
}

fn selected_tile(source: &Path, only: &BTreeSet<String>) -> Result<Tile> {
    let mut tile: Tile = serde_json::from_reader(BufReader::new(File::open(source)?))?;
    ensure!(
        tile.crs == "EPSG:25833" && tile.vertical_crs == "DHHN2016" && tile.axes == SOURCE_AXES,
        "The input lacks the surveyed Berlin model coordinate system"
    );
    tile.buildings
        .retain(|b| only.is_empty() || only.contains(&b.name));
    let mut names = BTreeSet::new();
    for building in &tile.buildings {
        ensure!(
            names.insert(building.name.clone()),
            "Repeated model name {}",
            building.name
        );
    }
    let missing: Vec<_> = only.difference(&names).collect();
    ensure!(
        missing.is_empty(),
        "Selected city models are absent: {missing:?}"
    );
    ensure!(
        !tile.buildings.is_empty(),
        "No city models in the selected tile"
    );
    Ok(tile)
}

fn collapsed_records(indices: &[[usize; 2]]) -> Vec<Value> {
    indices
        .iter()
        .map(|&[source, cover]| {
            json!({
                "sourceComponentIndex": source, "coverSourceComponentIndex": cover
            })
        })
        .collect()
}

fn output_stage(tile: Tile, source: &Path, out: &Path) -> Result<()> {
    let mut classes = BufWriter::new(File::create(out.join("cfgVehicles-city.hpp"))?);
    let mut templates = BufWriter::new(File::create(out.join("template-names.csv"))?);
    let mut positions = BufWriter::new(File::create(out.join("terrain-builder-pilot.txt"))?);
    writeln!(
        classes,
        "// Include inside CfgVehicles after declaring HouseNoDestruct."
    )?;
    write!(templates, "template,work_drive_model\r\n")?;
    fs::create_dir(out.join("models"))?;
    let mut records = Vec::new();
    for mut building in tile.buildings {
        building
            .verify_identity()
            .with_context(|| building.name.clone())?;
        let (p3d, changes) = building.build().with_context(|| building.name.clone())?;
        let file = format!("models/{}.p3d", building.name);
        let path = out.join(&file);
        p3d.write(&mut File::create(&path)?)
            .map_err(|error| anyhow::anyhow!("{error}"))?;
        let reread = model(&path)?;
        check_readback(&p3d, &reread)?;
        writeln!(
            classes,
            "class {}: HouseNoDestruct\n{{\n    model = \"\\{}\";\n}};",
            building.class_name, building.native_model_path
        )?;
        write!(
            templates,
            "{},P:\\{}\r\n",
            building.name, building.native_model_path
        )?;
        let [x, y, z] = building.dayz_xyz;
        writeln!(
            positions,
            "\"{}\";{:.4};{z:.4};0;0;0;1;{y:.4}",
            building.name,
            x + 200_000.
        )?;
        let mut record = json!({"name": building.name, "cityGmlId": building.city_gml_id, "className": building.class_name,
            "nativeModelPath": building.native_model_path, "dayzXYZ": building.dayz_xyz,
            "tile":building.tile, "originUtm":building.origin_utm, "file": file, "sha256": file_sha(&path)?,
            "interior":building.interior,
            "collisionComponents":building.collision_components.len() + building.roof_collision_slabs.len()
                + building.floor_collision_slabs.len() + building.wall_collision_slabs.len()
                - changes.collision.covered_collapses.len(),
            "coveredDegenerateCollision":collapsed_records(&changes.collision.covered_collapses),
            "normalizedCollisionWinding":changes.collision.reversed_rings,
            "lods": lod_statistics(&reread),
            "visualLodPolicy": building.visual_lod_policy,
            "visualOptimization": {
                "nearMergedFaces": changes.near_merged_faces,
                "farOmittedSurfaces": changes.far_omitted_surfaces,
                "farOmittedSourceFaces": changes.far_omitted_source_faces,
                "automaticPlinthFaces": changes.automatic_plinth_faces,
                "nearUnusedPointsRemoved": changes.near_unused_points_removed,
                "farUnusedPointsRemoved": changes.far_unused_points_removed
            }});
        if !changes.omitted_visual_faces.is_empty() {
            record["omittedDegenerateVisualFaces"] = json!(changes.omitted_visual_faces);
        }
        records.push(record);
    }
    classes.flush()?;
    templates.flush()?;
    positions.flush()?;
    let mut manifest = BufWriter::new(File::create(out.join("manifest.json"))?);
    serde_json::to_writer(
        &mut manifest,
        &json!({
            "format": "berlin-city-direct-mlod-1", "status": "verified_editable_mlod_native_validation_pending",
            "sourceGeometrySha256": file_sha(source)?, "world": "berlinfull", "crs": tile.crs,
            "verticalCrs": tile.vertical_crs, "axes": tile.axes, "attribution": tile.attribution,
            "license": tile.license, "buildings": records,
        }),
    )?;
    writeln!(manifest)?;
    manifest.flush()?;
    Ok(())
}

fn export(source: &Path, out: &Path, only: BTreeSet<String>) -> Result<()> {
    ensure!(
        !out.exists() && !out.is_symlink(),
        "Use a new city model output directory"
    );
    let parent = out.parent().context("City model output needs a parent")?;
    let scratch = parent.join(format!(".city-mlod-export-{}", std::process::id()));
    let tile = selected_tile(source, &only)?;
    fs::create_dir(&scratch)?;
    let result = output_stage(tile, source, &scratch).and_then(|_| {
        ensure!(
            !out.exists() && !out.is_symlink(),
            "City model output appeared during export"
        );
        fs::rename(&scratch, out)?;
        Ok(())
    });
    if result.is_err() {
        fs::remove_dir_all(&scratch)?;
    }
    result
}

fn audit(source: &Path, only: BTreeSet<String>) -> Result<()> {
    let tile = selected_tile(source, &only)?;
    let count = tile.buildings.len();
    let mut invalid = Vec::new();
    let mut repaired = Vec::new();
    for mut building in tile.buildings {
        let result = building.verify_identity().and_then(|_| building.build());
        match result {
            Ok((_, changes))
                if !changes.collision.covered_collapses.is_empty()
                    || !changes.collision.reversed_rings.is_empty()
                    || !changes.omitted_visual_faces.is_empty() =>
            {
                let mut record = json!({
                    "name": building.name, "cityGmlId": building.city_gml_id,
                    "coveredDegenerateCollision": collapsed_records(&changes.collision.covered_collapses),
                    "normalizedCollisionWinding": changes.collision.reversed_rings
                });
                if !changes.omitted_visual_faces.is_empty() {
                    record["omittedDegenerateVisualFaces"] = json!(changes.omitted_visual_faces);
                }
                repaired.push(record);
            }
            Ok(_) => {}
            Err(error) => invalid.push(json!({
                "name": building.name, "cityGmlId": building.city_gml_id,
                "error": format!("{error:#}")
            })),
        }
    }
    let mut stdout = BufWriter::new(std::io::stdout().lock());
    serde_json::to_writer(
        &mut stdout,
        &json!({
            "format": "berlin-city-direct-mlod-audit-1", "sourceGeometrySha256": file_sha(source)?,
            "requested": count, "valid": count - invalid.len(), "invalid": invalid, "repaired": repaired
        }),
    )?;
    writeln!(stdout)?;
    stdout.flush()?;
    ensure!(
        invalid.is_empty(),
        "{} city models failed the geometry audit",
        invalid.len()
    );
    Ok(())
}

fn model_names(paths: &[PathBuf]) -> BTreeSet<String> {
    paths
        .iter()
        .map(|path| path.to_string_lossy().into_owned())
        .collect()
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    match args.as_slice() {
        [command, source, out, only @ ..] if command.as_os_str() == "export" => {
            export(source, out, model_names(only))
        }
        [command, source, only @ ..] if command.as_os_str() == "audit" => {
            audit(source, model_names(only))
        }
        [command, blender, direct] if command.as_os_str() == "compare" => {
            let reference = model(blender)?;
            let candidate = model(direct)?;
            check_core_lods(&reference, &candidate)?;
            println!(
                "{}",
                json!({"equalCoreMlodGeometry": true, "blender": lod_statistics(&reference),
                "direct": lod_statistics(&candidate), "nativeValidationPending": true})
            );
            Ok(())
        }
        _ => bail!(
            "Usage: berlin-city-mlod export GEOMETRY_JSON NEW_DIRECTORY [MODEL_NAME...] | audit GEOMETRY_JSON [MODEL_NAME...] | compare BLENDER_MLOD DIRECT_MLOD"
        ),
    }
}

#[cfg(test)]
mod visual_tests {
    use super::*;

    fn with_repeated_point() -> RawMesh {
        RawMesh {
            vertices: vec![[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [1., 0., 0.]],
            faces: vec![vec![0, 1, 3], vec![0, 1, 2]],
        }
    }

    #[test]
    fn omits_only_repeated_coordinate_visual_triangle() {
        let (mesh, omitted) = with_repeated_point().visual_mesh().unwrap();
        assert_eq!(omitted, [0]);
        assert_eq!(mesh.faces, [vec![0, 1, 2]]);
        assert_eq!(mesh.points.len(), 4);
        assert!(with_repeated_point().mesh().is_err());
    }

    #[test]
    fn omits_distinct_collinear_visual_triangle() {
        let mut collinear = with_repeated_point();
        collinear.vertices[3] = [2., 0., 0.];
        assert!(zero_area_visual_triangle(
            &collinear.vertices,
            &collinear.faces[0]
        ));
        let (mesh, omitted) = collinear.visual_mesh().unwrap();
        assert_eq!(omitted, [0]);
        assert_eq!(mesh.faces, [vec![0, 1, 2]]);
    }

    #[test]
    fn shared_resolution_merge_matches_independent_near_and_far_meshes() {
        let mesh = RawMesh {
            vertices: vec![[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [0., 1., 0.]],
            faces: vec![vec![0, 1, 2], vec![0, 2, 3]],
        }.mesh().unwrap();
        let expected = mesh.coalesce_planar_pairs();
        assert_eq!(expected.faces.len(), 1);
        assert!(shared_visual_mesh(&mesh, false, false).is_none());
        for (near, far) in [(true, false), (false, true), (true, true)] {
            let shared = shared_visual_mesh(&mesh, near, far).unwrap();
            assert_eq!(shared.faces, expected.faces);
            assert_eq!(shared.points, expected.points);
        }
        // Opt-out still preserves the unmerged source faces.
        assert_eq!(mesh.faces.len(), 2);
    }

    #[test]
    fn resolution_compaction_keeps_exact_corner_payload_and_distinct_points() {
        let mesh = RawMesh {
            vertices: vec![[8.,8.,8.], [0.,0.,0.], [1.,0.,0.], [0.,1.,0.],
                           [0.,0.,0.], [9.,9.,9.]],
            faces: vec![vec![1,2,3], vec![4,3,2]],
        }.mesh().unwrap();
        let mut lod = LOD::new(1.);
        mesh.append_mapped(&mut lod, "test_finish_wood_co.paa", false, None, "test.rvmat").unwrap();
        let snapshot = |lod: &LOD| lod.faces.iter().map(|face| {
            (face.texture.clone(), face.material.clone(), face.flags,
             face.vertices.iter().map(|v| {
                 let p = &lod.points[v.point_index as usize];
                 (p.coords, p.flags, v.normal_index, v.uv)
             }).collect::<Vec<_>>())
        }).collect::<Vec<_>>();
        let before = snapshot(&lod);
        let normals = lod.face_normals.clone();
        assert_eq!(compact_visual_points(&mut lod).unwrap(), 2);
        assert_eq!(lod.points.len(), 4);
        assert_eq!(snapshot(&lod), before);
        assert_eq!(lod.face_normals, normals);
        // Coincident but distinct points must not be welded.
        assert_ne!(lod.faces[0].vertices[0].point_index, lod.faces[1].vertices[0].point_index);
        assert_eq!(compact_visual_points(&mut lod).unwrap(), 0);
        mesh::flat_shading(&mut lod);
        assert!(compact_visual_points(&mut lod).is_err());
    }

    #[test]
    fn resolution_compaction_rejects_bad_indices_and_collision_lods() {
        let mesh = RawMesh {
            vertices: vec![[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]],
            faces: vec![vec![0,1,2]],
        }.mesh().unwrap();
        let mut lod = LOD::new(3.);
        mesh.append(&mut lod, "", false).unwrap();
        lod.faces[0].vertices[0].point_index = 99;
        assert!(compact_visual_points(&mut lod).is_err());
        assert_eq!(lod.points.len(), 3);
        assert_eq!(lod.faces[0].vertices[0].point_index, 99);
        assert!(compact_visual_points(&mut LOD::new(GEOMETRY)).is_err());
    }

    #[test]
    fn invalid_indices_and_nonzero_thin_faces_still_fail_validation() {
        let mut invalid = with_repeated_point();
        invalid.faces[0] = vec![0, 1, 1];
        assert!(invalid.visual_mesh().is_err());
        let mut thin = with_repeated_point();
        thin.vertices[3] = [2., 1e-12, 0.];
        assert!(!zero_area_visual_triangle(&thin.vertices, &thin.faces[0]));
        assert!(thin.visual_mesh().is_err());
    }
}
