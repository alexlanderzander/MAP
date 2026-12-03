//! Write source MLODs for surveyed streets preplaced on the existing terrain.
use anyhow::{bail, ensure, Context, Result};
use dayzmake_core::p3d::{Face, Point, Tagg, Vertex, LOD, P3D};
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    env,
    fs::{self, File},
    io::{BufWriter, Write},
    path::{Path, PathBuf},
};

const WORLD_ORIGIN: [f64; 2] = [368_000., 5_796_000.];
const WORLD_METRES: f64 = 49_152.;
const TILE_METRES: f64 = 96.;
const ROAD_OFFSET_M: f64 = 0.045;
const DETAIL_OFFSET_M: f64 = 0.075;
const GEOMETRY: f32 = 1e13;
const ROADWAY: f32 = 3e15;
const ROADWAY_TEXTURE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
const MODEL_PREFIX: &str = "riffy/berlinfull/models/streets";
const DETAIL_MODEL_PREFIX: &str = "riffy/berlinfull/models/street_details";

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Carriageway,
    Cycleway,
    Sidewalk,
    Curb,
    Tram,
}

impl Kind {
    fn name(self) -> &'static str {
        match self {
            Self::Carriageway => "carriageway",
            Self::Cycleway => "cycleway",
            Self::Sidewalk => "sidewalk",
            Self::Curb => "curb",
            Self::Tram => "tram",
        }
    }

    fn texture(self) -> &'static str {
        match self {
            Self::Carriageway => "#(argb,8,8,3)color(0.18,0.19,0.19,1,co)",
            Self::Cycleway => "#(argb,8,8,3)color(0.33,0.20,0.17,1,co)",
            Self::Sidewalk => "#(argb,8,8,3)color(0.48,0.47,0.44,1,co)",
            Self::Curb => "#(argb,8,8,3)color(0.62,0.61,0.58,1,co)",
            Self::Tram => "#(argb,8,8,3)color(0.30,0.26,0.23,1,co)",
        }
    }

    fn is_detail(self) -> bool {
        matches!(self, Self::Curb | Self::Tram)
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Survey {
    format: String,
    world: String,
    horizontal_crs: String,
    vertical_crs: String,
    terrain_sha256: String,
    surface_offset_m: f64,
    bridge_landing: Option<serde_json::Value>,
    physics: Option<String>,
    tiles: Vec<Tile>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Tile {
    name: String,
    kind: Kind,
    origin_utm: [f64; 3],
    #[serde(rename = "dayzXYZ")]
    dayz_xyz: [f64; 3],
    vertices: Vec<[f64; 3]>,
    faces: Vec<[usize; 3]>,
    source_area_m2: f64,
    meshed_area_m2: f64,
    max_terrain_offset_error_m: Option<f64>,
    elevation_source: Option<String>,
}

fn close(a: f64, b: f64, tolerance: f64) -> bool {
    (a - b).abs() <= tolerance
}

fn valid_sha(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn landing_tiles(survey: &Survey) -> Result<BTreeSet<String>> {
    let Some(landing) = &survey.bridge_landing else {
        return Ok(BTreeSet::new());
    };
    ensure!(
        landing["axis"] == "3446063A2"
            && landing["side"] == "end"
            && landing["baseMeshSha256"].as_str().is_some_and(valid_sha)
            && landing["bdomSha256"].as_str().is_some_and(valid_sha),
        "Missing measured provenance for the Potsdamer approach"
    );
    let tiles = landing["tiles"]
        .as_array()
        .context("Missing corrected road tile list")?;
    let declared = tiles
        .iter()
        .map(|tile| {
            tile.as_str()
                .map(str::to_owned)
                .context("Invalid corrected road tile name")
        })
        .collect::<Result<BTreeSet<_>>>()?;
    let existing = survey
        .tiles
        .iter()
        .map(|tile| &tile.name)
        .collect::<BTreeSet<_>>();
    ensure!(
        !declared.is_empty()
            && declared.len() == tiles.len()
            && declared.iter().all(|tile| existing.contains(tile)),
        "The measured approach does not match the declared road tiles"
    );
    Ok(declared)
}

fn tile_number(value: &str) -> Result<f64> {
    ensure!(
        value.len() == 4 && value.bytes().all(|byte| byte.is_ascii_digit()),
        "Invalid road tile row or column"
    );
    let number: u16 = value.parse()?;
    let center = TILE_METRES * (f64::from(number) + 0.5);
    ensure!(center < WORLD_METRES, "Road tile outside BerlinFull");
    Ok(center)
}

impl Tile {
    fn check_placement(&self) -> Result<()> {
        let (row, column) = self
            .name
            .strip_prefix(&format!("berlin_road_{}_", self.kind.name()))
            .and_then(|id| id.split_once('_'))
            .context("Tile name differs from the street category or grid")?;
        let (x, z) = (tile_number(column)?, tile_number(row)?);
        let [east, north, y] = self.origin_utm;
        ensure!(
            self.dayz_xyz == [x, y, z]
                && close(east, x + WORLD_ORIGIN[0], 1e-6)
                && close(north, z + WORLD_ORIGIN[1], 1e-6)
                && y.abs() <= 8192.,
            "Absolute placement differs from the surveyed EPSG:25833 anchor"
        );
        Ok(())
    }
}

fn property(name: &str, value: &str) -> Tagg {
    let mut payload = vec![0; 128];
    payload[..name.len()].copy_from_slice(name.as_bytes());
    payload[64..64 + value.len()].copy_from_slice(value.as_bytes());
    Tagg::new(1, "#Property#", payload)
}

fn cross([a, b, c]: [[f64; 3]; 3]) -> [f64; 3] {
    let [u, v, w] = std::array::from_fn(|i| b[i] - a[i]);
    let [x, y, z] = std::array::from_fn(|i| c[i] - a[i]);
    [v * z - w * y, w * x - u * z, u * y - v * x]
}

struct Surface {
    points: Vec<[f32; 3]>,
    normals: Vec<[f32; 3]>,
    faces: Vec<[usize; 3]>,
    native_area_m2: f64,
    max_world_coordinate_error_m: f64,
}

impl Surface {
    fn prepare(tile: &Tile) -> Result<Self> {
        tile.check_placement()?;
        ensure!(
            (3..=u16::MAX as usize).contains(&tile.vertices.len())
                && (1..=usize::from(u16::MAX) / 3).contains(&tile.faces.len()),
            "Road tile outside native vertex or face budget"
        );
        match tile.elevation_source.as_deref() {
            None => ensure!(
                tile.max_terrain_offset_error_m
                    .is_some_and(|v| (0. ..=0.00001).contains(&v)),
                "Surveyed mesh does not match the terrain triangles"
            ),
            Some("surveyed_bridge_landing") => ensure!(
                tile.max_terrain_offset_error_m.is_none(),
                "A measured bridge approach must distinguish its vertical profile from the terrain"
            ),
            Some(_) => bail!("Unknown street elevation source"),
        }
        let mut max_world_coordinate_error_m: f64 = 0.;
        let points = tile
            .vertices
            .iter()
            .map(|&[east, north, up]| {
                ensure!(
                    east.abs() <= TILE_METRES / 2. + 1e-6
                        && north.abs() <= TILE_METRES / 2. + 1e-6
                        && up.abs() <= 8192.,
                    "Road vertex lies outside the local tile or elevation range"
                );
                // DayZ uses X east, Y elevation, and Z north.
                let expected = [east, up, north];
                let points = expected.map(|value| value as f32);
                for (axis, local) in points.into_iter().enumerate() {
                    let origin = tile.dayz_xyz[axis];
                    let transformed = f64::from(origin as f32 + local);
                    max_world_coordinate_error_m = max_world_coordinate_error_m
                        .max((transformed - (origin + expected[axis])).abs());
                }
                Ok(points)
            })
            .collect::<Result<Vec<_>>>()?;
        // The global 49,152 m map is a native f32 frame (up to 3.91 mm ULP).
        ensure!(
            max_world_coordinate_error_m <= 0.0021,
            "Road placement lost native coordinate precision"
        );

        let mut unique = BTreeSet::new();
        let mut referenced = vec![false; points.len()];
        let mut area = 0.;
        let mut native_area = 0.;
        let mut normals = Vec::with_capacity(tile.faces.len());
        for &face in &tile.faces {
            let mut corners = face;
            corners.sort_unstable();
            ensure!(
                corners[0] != corners[1]
                    && corners[1] != corners[2]
                    && corners[2] < points.len()
                    && unique.insert(corners),
                "Road face has repeated, duplicate or invalid vertex indices"
            );
            for index in face {
                referenced[index] = true;
            }
            let survey_area = cross(face.map(|index| tile.vertices[index]))[2] / 2.;
            let normal = cross(face.map(|index| points[index].map(f64::from)));
            // Horizontal CCW (east/north) becomes negative Y in source MLOD.
            // Native Binarize reverses this order, as in the verified bridge.
            ensure!(
                survey_area > 0. && normal[1] < 0.,
                "Road face is degenerate or has the wrong horizontal winding"
            );
            area += survey_area;
            native_area -= normal[1] / 2.;
            let length = normal.iter().map(|value| value * value).sum::<f64>().sqrt();
            normals.push(normal.map(|value| (value / length) as f32));
        }
        ensure!(
            referenced.into_iter().all(|used| used),
            "Road tile has unreferenced vertices"
        );
        ensure!(
            tile.source_area_m2 > 0.
                && tile.source_area_m2 <= TILE_METRES * TILE_METRES + 0.00001
                && tile.meshed_area_m2 > 0.
                && tile.meshed_area_m2 <= tile.source_area_m2 + 0.00001
                && close(area, tile.meshed_area_m2, 0.00001),
            "Indexed road triangles differ from the audited horizontal mesh area"
        );
        Ok(Self {
            points,
            normals,
            faces: tile.faces.clone(),
            native_area_m2: native_area,
            max_world_coordinate_error_m,
        })
    }

    fn uv(tile: &Tile, [x, _, z]: [f32; 3]) -> (f32, f32) {
        (
            (tile.dayz_xyz[0] as f32 + x) / 8.,
            (tile.dayz_xyz[2] as f32 + z) / 8.,
        )
    }

    fn surface_lod(&self, tile: &Tile, resolution: f32, texture: &str) -> LOD {
        let mut lod = LOD::new(resolution);
        lod.points.extend(self.points.iter().map(|&[x, y, z]| {
            let mut point = Point::new();
            point.coords = (x, y, z);
            point
        }));
        lod.face_normals
            .extend(self.normals.iter().map(|&[x, y, z]| (x, y, z)));
        for (face_index, indices) in self.faces.iter().enumerate() {
            let mut face = Face::new();
            face.texture = texture.to_owned();
            for &index in indices {
                let mut vertex = Vertex::new();
                vertex.point_index = index as u32;
                vertex.normal_index = face_index as u32;
                vertex.uv = Self::uv(tile, self.points[index]);
                face.vertices.push(vertex);
            }
            lod.faces.push(face);
        }
        lod
    }

    fn mlod(&self, tile: &Tile) -> P3D {
        let mut render = self.surface_lod(tile, 0., tile.kind.texture());
        let mut geometry = LOD::new(GEOMETRY);
        if !tile.kind.is_detail() {
            render
                .taggs
                .extend([property("class", "road"), property("map", "road")]);
            geometry
                .taggs
                .extend([property("class", "road"), property("map", "road")]);
        }
        render.taggs.push(property("lodnoshadow", "1"));
        geometry
            .taggs
            .extend([property("autocenter", "0"), property("damage", "no")]);
        let mut model = P3D::new(0x101);
        model.lods.extend([render, geometry]);
        if !tile.kind.is_detail() {
            model
                .lods
                .push(self.surface_lod(tile, ROADWAY, ROADWAY_TEXTURE));
        }
        model
    }

    fn verify(&self, tile: &Tile, model: &P3D) -> Result<()> {
        let detail = tile.kind.is_detail();
        let expected_lods: &[f32] = if detail {
            &[0., GEOMETRY]
        } else {
            &[0., GEOMETRY, ROADWAY]
        };
        ensure!(
            model.version == 0x101
                && model
                    .lods
                    .iter()
                    .map(|lod| lod.resolution)
                    .eq(expected_lods.iter().copied()),
            "Street model has unexpected LOD membership"
        );
        for index in [0, 1] {
            let props = model.lods[index].properties();
            ensure!(
                ["class", "map"].iter().all(|key| props
                    .iter()
                    .any(|(name, value)| name == key && value == "road")
                    != detail),
                "MLOD road properties do not match its rendering or Roadway role"
            );
        }
        let geometry = &model.lods[1];
        ensure!(
            geometry.points.is_empty()
                && geometry.face_normals.is_empty()
                && geometry.faces.is_empty()
                && geometry
                    .properties()
                    .iter()
                    .any(|(key, value)| key == "autocenter" && value == "0"),
            "Road Geometry added rigid collision or lost the surveyed model origin"
        );
        for (index, texture) in std::iter::once((0, tile.kind.texture()))
            .chain((!detail).then_some((2, ROADWAY_TEXTURE)))
        {
            let lod = &model.lods[index];
            ensure!(
                lod.points
                    .iter()
                    .map(|p| p.coords)
                    .eq(self.points.iter().map(|&[x, y, z]| (x, y, z)))
                    && lod
                        .face_normals
                        .iter()
                        .copied()
                        .eq(self.normals.iter().map(|&[x, y, z]| (x, y, z)))
                    && lod.faces.len() == self.faces.len(),
                "Road LOD vertices, normals or face count changed after MLOD readback"
            );
            for (face_index, (face, indices)) in lod.faces.iter().zip(&self.faces).enumerate() {
                ensure!(
                    face.texture == texture
                        && face.material.is_empty()
                        && face.vertices.len() == indices.len()
                        && face.vertices.iter().zip(indices).all(|(vertex, &index)| {
                            vertex.point_index as usize == index
                                && vertex.normal_index as usize == face_index
                                && vertex.uv == Self::uv(tile, self.points[index])
                        }),
                    "Road face geometry, winding, texture or UV changed after MLOD readback"
                );
            }
        }
        Ok(())
    }
}

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn export(source: &Path, out: &Path) -> Result<usize> {
    let bytes = fs::read(source)?;
    let source_sha = sha(&bytes);
    let mut survey: Survey = serde_json::from_slice(&bytes)?;
    drop(bytes);
    let detail = survey.format == "berlin-terrain-street-details-1";
    let expected_offset = if detail {
        DETAIL_OFFSET_M
    } else {
        ROAD_OFFSET_M
    };
    let prefix = if detail {
        DETAIL_MODEL_PREFIX
    } else {
        MODEL_PREFIX
    };
    ensure!(
        (detail || survey.format == "berlin-terrain-street-meshes-1")
            && survey.world == "berlinfull"
            && survey.horizontal_crs == "EPSG:25833"
            && survey.vertical_crs == "DHHN2016"
            && survey.surface_offset_m == expected_offset
            && (!detail
                || (survey.physics.as_deref() == Some("visual_only")
                    && survey.bridge_landing.is_none()))
            && valid_sha(&survey.terrain_sha256)
            && !survey.tiles.is_empty(),
        "Invalid surveyed road source metadata"
    );
    let corrected = landing_tiles(&survey)?;
    let models = out.join("models");
    fs::create_dir(&models)?;
    let mut placements = BufWriter::new(File::create_new(out.join("placements.tsv"))?);
    writeln!(placements, "id\tmodel\tx\ty\tz\tyaw\tscale\theight")?;
    survey.tiles.sort_unstable_by(|a, b| a.name.cmp(&b.name));
    let mut evidence = Vec::with_capacity(survey.tiles.len());
    for tile in survey.tiles {
        ensure!(
            tile.kind.is_detail() == detail,
            "Street mesh role differs from its manifest"
        );
        ensure!(
            tile.elevation_source.is_some() == corrected.contains(&tile.name),
            "Road elevations do not match the measured approach record: {}",
            tile.name
        );
        let surface = Surface::prepare(&tile).with_context(|| tile.name.clone())?;
        let model = format!("{prefix}/{}.p3d", tile.name);
        let filename = format!("models/{}.p3d", tile.name);
        let path = out.join(&filename);
        surface.mlod(&tile).write(&mut File::create_new(&path)?)?;
        let bytes = fs::read(&path)?;
        let reread = P3D::read(&mut bytes.as_slice())?;
        surface
            .verify(&tile, &reread)
            .with_context(|| tile.name.clone())?;
        let [x, y, z] = tile.dayz_xyz;
        writeln!(placements, "{}\t{model}\t{x}\t{y}\t{z}\t0\t1\t", tile.name)?;
        let mut row = json!({
            "name": tile.name, "kind": tile.kind.name(), "model": model, "file": filename,
            "originUtm": tile.origin_utm, "dayzXYZ": tile.dayz_xyz, "sha256": sha(&bytes),
            "vertices": surface.points.len(), "triangles": surface.faces.len(),
            "sourceAreaM2": tile.source_area_m2, "meshedAreaM2": tile.meshed_area_m2,
            "nativeModelAreaM2": surface.native_area_m2,
            "sourceMaxTerrainOffsetErrorM": tile.max_terrain_offset_error_m,
            "maxWorldCoordinateErrorM": surface.max_world_coordinate_error_m,
        });
        if let Some(source) = tile.elevation_source {
            row["elevationSource"] = json!(source);
        }
        evidence.push(row);
    }
    placements.flush()?;
    let mut manifest = json!({
        "format": if detail { "berlin-street-detail-native-mlod-1" } else { "berlin-street-native-mlod-1" },
        "status": "mlod_source_readback_only",
        "world": survey.world, "sourceManifestSha256": source_sha,
        "terrainSha256": survey.terrain_sha256, "surfaceOffsetM": survey.surface_offset_m,
        "modelPrefix": prefix, "tiles": evidence,
    });
    if detail {
        manifest["physics"] = json!("visual_only");
        manifest["lods"] = json!(["Resolution 0", "Geometry (empty)"]);
    } else {
        manifest["roadwayTexture"] = json!(ROADWAY_TEXTURE);
        manifest["lods"] = json!(["Resolution 0", "Geometry", "Roadway"]);
    }
    if let Some(landing) = survey.bridge_landing {
        manifest["bridgeLanding"] = landing;
    }
    let mut report = BufWriter::new(File::create_new(out.join("manifest.json"))?);
    serde_json::to_writer_pretty(&mut report, &manifest)?;
    writeln!(report)?;
    report.flush()?;
    Ok(evidence.len())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let [source, out] = args.as_slice() else {
        bail!("Usage: export_road_mlod SURVEY_MESHES.json NEW_OUTPUT_DIRECTORY");
    };
    ensure!(!out.exists() && !out.is_symlink(), "Output already exists");
    let temporary = out.with_extension(format!("street-partial-{}", std::process::id()));
    fs::create_dir(&temporary)?;
    let result = export(source, &temporary).and_then(|count| {
        ensure!(!out.exists() && !out.is_symlink(), "Output already exists");
        fs::rename(&temporary, out)?;
        println!("Verified {count} editable surveyed road models");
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

    fn sloped() -> Tile {
        Tile {
            name: "berlin_road_carriageway_0002_0001".to_owned(),
            kind: Kind::Carriageway,
            origin_utm: [368_144., 5_796_240., 35.],
            dayz_xyz: [144., 35., 240.],
            vertices: vec![
                [-2., -1., 0.045],
                [2., -1., 0.845],
                [2., 1., 1.245],
                [-2., 1., 0.445],
            ],
            faces: vec![[0, 1, 2], [0, 2, 3]],
            source_area_m2: 8.,
            meshed_area_m2: 8.,
            max_terrain_offset_error_m: Some(0.),
            elevation_source: None,
        }
    }

    #[test]
    fn preserves_local_axes_and_roadway_after_serialization() -> Result<()> {
        let tile = sloped();
        let surface = Surface::prepare(&tile)?;
        assert_eq!(surface.points[1], [2., 0.845, -1.]);
        assert_eq!(surface.native_area_m2, 8.);
        assert!(surface.normals.iter().all(|normal| normal[1] < 0.));
        let mut bytes = Vec::new();
        surface.mlod(&tile).write(&mut bytes)?;
        let mut parsed = P3D::read(&mut bytes.as_slice())?;
        surface.verify(&tile, &parsed)?;
        parsed.lods[2].faces[0].texture.clear();
        assert!(surface.verify(&tile, &parsed).is_err());
        Ok(())
    }

    #[test]
    fn visual_details_preserve_the_origin_without_roadway() -> Result<()> {
        for kind in [Kind::Curb, Kind::Tram] {
            let mut tile = sloped();
            tile.kind = kind;
            tile.name = format!("berlin_road_{}_0002_0001", kind.name());
            let surface = Surface::prepare(&tile)?;
            let mut bytes = Vec::new();
            surface.mlod(&tile).write(&mut bytes)?;
            let mut model = P3D::read(&mut bytes.as_slice())?;
            surface.verify(&tile, &model)?;
            assert_eq!(model.lods.len(), 2);
            assert!(model.lods[1].points.is_empty());
            model.lods.push(LOD::new(ROADWAY));
            assert!(surface.verify(&tile, &model).is_err());
        }
        Ok(())
    }

    #[test]
    fn rejects_a_wrong_anchor_or_surface_measurement() {
        let mut tile = sloped();
        tile.dayz_xyz[0] += 12.;
        assert!(Surface::prepare(&tile).is_err());
        let mut tile = sloped();
        tile.meshed_area_m2 -= 0.001;
        assert!(Surface::prepare(&tile).is_err());
    }

    #[test]
    fn rejects_changed_winding_and_duplicate_triangles() {
        let mut tile = sloped();
        tile.faces[0].reverse();
        assert!(Surface::prepare(&tile).is_err());
        let mut tile = sloped();
        tile.faces.push([1, 2, 0]);
        assert!(Surface::prepare(&tile).is_err());
    }
}
