use crate::{
    fetch::{sha, Artifact, Manifest},
    file_in,
    world::{Placement, Terrain},
    write_json, CRS, HEIGHT_DATUM, ORIGIN, WORLD_SIZE,
};
use anyhow::{ensure, Context, Result};
use masks::{in_bounds, Masks, Point};
use raster::Raster;
use serde::Serialize;
use serde_json::json;
use std::fs;
use std::path::{Path, PathBuf};

pub mod bulk;
mod masks;
mod raster;

const TILE_WIDTH: usize = 2_000;
const SAMPLE_GRID: usize = 8;
const STRUCTURE_CLEARANCE: f64 = 2.0;
const MEASURED_CLEARANCE: f64 = 7.0;
const MIN_HEIGHT: f32 = 4.0;
const MAX_HEIGHT: f32 = 45.0;
const SUPPORT_COUNT: usize = 6;
const SUPPORT_FRACTION: f32 = 0.65;
const LEAFY: &str = "dz/plants/tree/t_betulapendula_2f.p3d";

#[derive(Clone, Copy)]
struct Sampling {
    step: usize,
    inset: usize,
    require_woodland: bool,
}

impl Sampling {
    const DIAGNOSTIC: Self = Self {
        step: SAMPLE_GRID,
        inset: 2,
        require_woodland: false,
    };
    const FOREST: Self = Self {
        step: 25,
        inset: 8,
        require_woodland: true,
    };
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Tile {
    easting: i32,
    northing: i32,
}

impl Tile {
    fn parse(name: &str) -> Result<Self> {
        let (easting, northing) = name.split_once('_').context("Expected tile key EKM_NKM")?;
        let metres = |text: &str| -> Result<i32> {
            let km = text
                .parse::<i32>()
                .context("Expected integer tile kilometres")?;
            ensure!(km % 2 == 0, "The tile origin must use a 2 km boundary");
            km.checked_mul(1_000).context("Tile coordinates overflow")
        };
        let tile = Self {
            easting: metres(easting)?,
            northing: metres(northing)?,
        };
        let [w, s, e, n] = tile.bounds(0.0);
        ensure!(
            tile.name() == name
                && e > ORIGIN[0]
                && n > ORIGIN[1]
                && w < ORIGIN[0] + WORLD_SIZE
                && s < ORIGIN[1] + WORLD_SIZE,
            "The named tile is outside BerlinFull"
        );
        Ok(tile)
    }

    fn name(self) -> String {
        format!("{}_{}", self.easting / 1_000, self.northing / 1_000)
    }

    fn bounds(self, halo: f64) -> [f64; 4] {
        let e = f64::from(self.easting);
        let n = f64::from(self.northing);
        [
            e - halo,
            n - halo,
            e + TILE_WIDTH as f64 + halo,
            n + TILE_WIDTH as f64 + halo,
        ]
    }

    fn point(self, x: usize, z: usize) -> Point {
        [
            f64::from(self.easting) + x as f64 + 0.5,
            f64::from(self.northing) + z as f64 + 0.5,
        ]
    }
}

#[derive(Default, serde::Deserialize, Serialize)]
struct Counts {
    grid_cells_in_verified_coverage: usize,
    without_supported_canopy: usize,
    outside_verified_coverage: usize,
    near_measured_tree: usize,
    near_building: usize,
    near_water: usize,
    outside_woodland: usize,
    candidates: usize,
}

fn archive<'a>(
    manifest: &'a Manifest,
    root: &Path,
    source: &str,
    name: &str,
) -> Result<(&'a Artifact, PathBuf)> {
    let data = manifest
        .sources
        .get(source)
        .with_context(|| format!("Missing {source} inventory"))?;
    let mut matching = data.artifacts.iter().filter(|artifact| {
        Path::new(&artifact.path)
            .file_name()
            .is_some_and(|filename| filename == name)
    });
    let artifact = matching
        .next()
        .with_context(|| format!("No {source} tile {name}"))?;
    ensure!(matching.next().is_none(), "Duplicate {source} tile {name}");
    let file = file_in(root, &artifact.path)?;
    let checksum = artifact
        .sha256
        .as_deref()
        .context("Raster tile has no verified checksum")?;
    ensure!(
        Some(fs::metadata(&file)?.len()) == artifact.size && sha(&file)? == checksum,
        "The checked {source} archive changed: {}",
        file.display()
    );
    Ok((artifact, file))
}

fn canopy_height(surface: &Raster, ground: &Raster, x: usize, z: usize) -> f32 {
    let dom = surface.height(x, z);
    let dgm = ground.height(x, z);
    if dom.is_finite() && dgm.is_finite() {
        dom - dgm
    } else {
        f32::NAN
    }
}

fn crown(surface: &Raster, ground: &Raster, x: usize, z: usize) -> Option<f32> {
    let height = canopy_height(surface, ground, x, z);
    if !(MIN_HEIGHT..=MAX_HEIGHT).contains(&height) {
        return None;
    }
    let support_height = (height * SUPPORT_FRACTION).max(MIN_HEIGHT);
    let mut support = 0;
    for near_z in z - 1..=z + 1 {
        for near_x in x - 1..=x + 1 {
            let nearby = canopy_height(surface, ground, near_x, near_z);
            if !nearby.is_finite() {
                return None;
            }
            if (support_height..=MAX_HEIGHT).contains(&nearby) {
                support += 1;
            }
        }
    }
    (support >= SUPPORT_COUNT).then_some(height)
}

fn pick(
    surface: &Raster,
    ground: &Raster,
    x: usize,
    z: usize,
    sampling: Sampling,
) -> Option<(usize, usize, f32)> {
    let mut best = None::<(_, _, f32)>;
    for near_z in z + sampling.inset..z + sampling.step - sampling.inset {
        for near_x in x + sampling.inset..x + sampling.step - sampling.inset {
            if let Some(height) = crown(surface, ground, near_x, near_z) {
                if best.is_none_or(|(_, _, last)| height > last) {
                    best = Some((near_x, near_z, height));
                }
            }
        }
    }
    best
}

fn yaw(e: i32, n: i32) -> f64 {
    let value = (e as u32).wrapping_mul(0x9E37_79B9) ^ (n as u32).wrapping_mul(0x85EB_CA6B);
    f64::from((value ^ (value >> 16)) % 36_000) / 100.0
}

fn samples(
    tile: Tile,
    coverage: [f64; 4],
    surface: &Raster,
    ground: &Raster,
    masks: &Masks,
    sampling: Sampling,
    game_height: impl Fn(f64, f64) -> Result<f64>,
) -> Result<(Vec<Placement>, Counts)> {
    let mut counts = Counts::default();
    let mut placements = Vec::new();
    for z in (0..TILE_WIDTH).step_by(sampling.step) {
        for x in (0..TILE_WIDTH).step_by(sampling.step) {
            let far = sampling.step - sampling.inset - 1;
            let southwest = tile.point(x + sampling.inset, z + sampling.inset);
            let northeast = tile.point(x + far, z + far);
            if !in_bounds(southwest, coverage) || !in_bounds(northeast, coverage) {
                counts.outside_verified_coverage += 1;
                continue;
            }
            counts.grid_cells_in_verified_coverage += 1;
            let Some((near_x, near_z, height)) = pick(surface, ground, x, z, sampling) else {
                counts.without_supported_canopy += 1;
                continue;
            };
            let point = tile.point(near_x, near_z);
            if masks.measured_near(point) {
                counts.near_measured_tree += 1;
                continue;
            }
            if masks.building(point) {
                counts.near_building += 1;
                continue;
            }
            if masks.water(point) {
                counts.near_water += 1;
                continue;
            }
            if sampling.require_woodland && !masks.woodland_contains(point) {
                counts.outside_woodland += 1;
                continue;
            }
            let [world_x, world_z] = [point[0] - ORIGIN[0], point[1] - ORIGIN[1]];
            let (cell_e, cell_n) = (tile.easting + x as i32, tile.northing + z as i32);
            placements.push(Placement {
                id: format!("canopy-{cell_e}-{cell_n}"),
                model: LEAFY.into(),
                x: world_x,
                y: game_height(world_x, world_z)?,
                z: world_z,
                yaw: yaw(cell_e, cell_n),
                scale: 1.0,
                height: Some(f64::from(height)),
                pitch: 0.0,
                roll: 0.0,
            });
        }
    }
    counts.candidates = placements.len();
    Ok((placements, counts))
}

pub fn export(sources: &Path, tile: &str, terrain_path: &Path, output: &Path) -> Result<()> {
    let tile = Tile::parse(tile)?;
    let (manifest, root) = Manifest::load(sources)?;
    let [tw, ts, te, tn] = tile.bounds(0.0);
    let [w, s, e, n] = manifest.bounds.0;
    let coverage = [
        tw.max(w + MEASURED_CLEARANCE),
        ts.max(s + MEASURED_CLEARANCE),
        te.min(e - MEASURED_CLEARANCE),
        tn.min(n - MEASURED_CLEARANCE),
    ];
    ensure!(
        coverage[0] < coverage[2] && coverage[1] < coverage[3],
        "No tile area with a verified vector-data halo"
    );
    let key = tile.name();
    let (dgm, dgm_file) = archive(&manifest, &root, "DGM1", &format!("DGM1_{key}.zip"))?;
    let (dom, dom_file) = archive(&manifest, &root, "bDOM", &format!("{key}.zip"))?;
    let masks = Masks::from_sources(&manifest, &root, tile)?;
    let dgm_raster = Raster::read_zip(&dgm_file, tile)?;
    let dom_raster = Raster::read_zip(&dom_file, tile)?;
    let terrain = Terrain::read(terrain_path)?;
    let (placements, counts) = samples(
        tile,
        coverage,
        &dom_raster,
        &dgm_raster,
        &masks,
        Sampling::DIAGNOSTIC,
        |x, z| terrain.ground(x, z),
    )?;
    let sources_sha256 = sha(sources)?;
    let terrain_sha256 = sha(terrain_path)?;

    fs::create_dir(output).with_context(|| format!("Creating {}", output.display()))?;
    let mut tsv = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .from_path(output.join("canopy-placements.tsv"))?;
    for placement in &placements {
        tsv.serialize(placement)?;
    }
    if placements.is_empty() {
        tsv.write_record(crate::world::PLACEMENT_TSV_HEADER)?;
    }
    tsv.flush()?;
    write_json(
        &output.join("canopy-provenance.json"),
        &json!({
            "version": 1,
            "kind": "inferred_canopy_candidates",
            "tile": key,
            "crs": CRS,
            "height_datum": HEIGHT_DATUM,
            "vector_verified_bounds": coverage,
            "source_manifest_sha256": sources_sha256,
            "terrain_sha256": terrain_sha256,
            "dgm1": dgm,
            "bdom": dom,
            "dgm_valid_samples": dgm_raster.samples,
            "bdom_valid_samples": dom_raster.samples,
            "measured_points_without_geometry": masks.measured_missing_geometry,
            "grid_metres": SAMPLE_GRID,
            "minimum_height_metres": MIN_HEIGHT,
            "maximum_height_metres": MAX_HEIGHT,
            "minimum_crown_support_count": SUPPORT_COUNT,
            "minimum_crown_support_fraction": SUPPORT_FRACTION,
            "building_water_clearance_metres": STRUCTURE_CLEARANCE,
            "measured_tree_clearance_metres": MEASURED_CLEARANCE,
            "counts": counts,
        }),
    )?;
    println!(
        "{key}: {} canopy candidates, {} near measured trees, {} near buildings, {} near water",
        counts.candidates, counts.near_measured_tree, counts.near_building, counts.near_water
    );
    Ok(())
}

#[cfg(test)]
mod tests;
