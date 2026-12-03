use super::{
    archive,
    masks::{parse_point, Kind, LAYERS},
    samples, Counts, Masks, Raster, Sampling, Tile, MAX_HEIGHT, MEASURED_CLEARANCE, MIN_HEIGHT,
    STRUCTURE_CLEARANCE, SUPPORT_COUNT, SUPPORT_FRACTION, TILE_WIDTH,
};
use crate::{
    fetch::{feature_page, sha, Manifest},
    file_in,
    world::Terrain,
    write_json, Bounds, CRS, HEIGHT_DATUM, ORIGIN,
};
use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{BufRead, BufReader, BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const WOODLAND_FILE: &str = "woodland-epsg25833.geojsonl.gz";
const MAX_RECORD_BYTES: u64 = 8 * 1024 * 1024;
const WIDTH: i32 = TILE_WIDTH as i32;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct OsmCoverage {
    format: String,
    world: String,
    crs: String,
    bbox: [f64; 4],
    osm_source: String,
    osm_sha256: String,
    osm_license: String,
    osm_attribution: String,
}

#[derive(Default, Serialize)]
struct VectorCounts {
    pages: usize,
    features: BTreeMap<String, usize>,
    measured_without_geometry: usize,
    woodland_features: usize,
    indexed_geometry_copies: usize,
}

#[derive(Serialize)]
struct Summary {
    tile: String,
    dgm_sha256: String,
    bdom_sha256: String,
    dgm_valid_samples: usize,
    bdom_valid_samples: usize,
    counts: Counts,
}

fn tiles(manifest: &Manifest, source: &str, prefix: &str) -> Result<BTreeSet<Tile>> {
    let data = manifest
        .sources
        .get(source)
        .with_context(|| format!("Missing {source} inventory"))?;
    let mut keys = BTreeSet::new();
    for artifact in &data.artifacts {
        let name = Path::new(&artifact.path)
            .file_name()
            .and_then(|part| part.to_str())
            .and_then(|name| name.strip_prefix(prefix)?.strip_suffix(".zip"))
            .with_context(|| format!("Unexpected {source} archive {}", artifact.path))?;
        ensure!(
            keys.insert(Tile::parse(name)?),
            "Duplicate {source} tile {name}"
        );
    }
    ensure!(!keys.is_empty(), "Empty {source} raster inventory");
    Ok(keys)
}

fn geometry_bounds(geometry: &Value) -> Result<[f64; 4]> {
    fn visit(value: &Value, levels: u8, bounds: &mut [f64; 4]) -> Result<()> {
        if levels == 0 {
            let [x, z] = parse_point(value)?;
            bounds[0] = bounds[0].min(x);
            bounds[1] = bounds[1].min(z);
            bounds[2] = bounds[2].max(x);
            bounds[3] = bounds[3].max(z);
        } else {
            let parts = value
                .as_array()
                .context("Expected geometry coordinate array")?;
            ensure!(!parts.is_empty(), "Empty geometry coordinate array");
            for part in parts {
                visit(part, levels - 1, bounds)?;
            }
        }
        Ok(())
    }

    let depth = match geometry["type"].as_str() {
        Some("Point") => 0,
        Some("Polygon") => 2,
        Some("MultiPolygon") => 3,
        _ => bail!("Expected Point, Polygon or MultiPolygon"),
    };
    let mut bounds = [
        f64::INFINITY,
        f64::INFINITY,
        f64::NEG_INFINITY,
        f64::NEG_INFINITY,
    ];
    visit(&geometry["coordinates"], depth, &mut bounds)?;
    Ok(bounds)
}

struct Spools {
    directory: PathBuf,
    tile_writers: BTreeMap<Tile, Option<BufWriter<File>>>,
    counts: VectorCounts,
}

impl Spools {
    fn new(directory: PathBuf, tiles: &[Tile]) -> Result<Self> {
        fs::create_dir(&directory)?;
        Ok(Self {
            directory,
            tile_writers: tiles.iter().map(|&tile| (tile, None)).collect(),
            counts: VectorCounts::default(),
        })
    }

    fn index(&mut self, kind: Kind, geometry: &Value) -> Result<()> {
        if matches!(kind, Kind::Tree) && geometry.is_null() {
            self.counts.measured_without_geometry += 1;
            return Ok(());
        }
        let [w, s, e, n] = geometry_bounds(geometry)?;
        let padding = kind.halo();
        let tile_grid = |metres: f64| (metres as i32).div_euclid(WIDTH);
        for column in tile_grid(w - padding)..=tile_grid(e + padding) {
            for row in tile_grid(s - padding)..=tile_grid(n + padding) {
                let tile = Tile {
                    easting: column * WIDTH,
                    northing: row * WIDTH,
                };
                let Some(slot) = self.tile_writers.get_mut(&tile) else {
                    continue;
                };
                if slot.is_none() {
                    let path = self.directory.join(tile.name());
                    *slot = Some(BufWriter::new(File::create_new(path)?));
                }
                let writer = slot.as_mut().unwrap();
                serde_json::to_writer(&mut *writer, &(kind, geometry))?;
                writer.write_all(b"\n")?;
                self.counts.indexed_geometry_copies += 1;
            }
        }
        Ok(())
    }

    fn official_layers(&mut self, manifest: &Manifest, root: &Path) -> Result<()> {
        manifest.verify_selected(root, LAYERS)?;
        for layer in LAYERS {
            let mut features = 0;
            for item in &manifest.sources[layer].artifacts {
                let page = feature_page(&file_in(root, &item.path)?)?;
                let page = page["features"].as_array().unwrap();
                ensure!(
                    item.feature_count == Some(page.len()),
                    "Invalid feature count in {}",
                    item.path
                );
                self.counts.pages += 1;
                for feature in page {
                    self.index(Kind::vector_layer(layer), &feature["geometry"])
                        .with_context(|| format!("{layer} geometry {}", feature["id"]))?;
                    features += 1;
                }
            }
            ensure!(
                manifest.sources[layer].expected_features == Some(features),
                "Incomplete vector layer {layer}"
            );
            self.counts.features.insert(layer.into(), features);
        }
        Ok(())
    }

    fn woodlands_only(&mut self, path: &Path) -> Result<()> {
        let path = path.canonicalize()?;
        let mut gzip = Command::new("gzip")
            .args(["-dc", "--"])
            .arg(path)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .spawn()
            .context("Opening the local OSM woodland gzip")?;
        let stdout = gzip.stdout.take().context("No woodland gzip output")?;
        let result = read_records(BufReader::new(stdout), |feature: Value| {
            ensure!(
                feature["type"] == "Feature"
                    && feature["properties"]["osmId"].as_str().is_some()
                    && matches!(
                        feature["properties"]["osmType"].as_str(),
                        Some("way" | "relation")
                    ),
                "Woodland geometry must identify an OSM feature"
            );
            self.index(Kind::Woodland, &feature["geometry"])?;
            self.counts.woodland_features += 1;
            Ok(())
        });
        let status = gzip.wait()?;
        result?;
        ensure!(
            status.success(),
            "Reading or verifying woodland gzip failed"
        );
        ensure!(self.counts.woodland_features != 0, "Empty woodland source");
        self.tile_writers.retain(|_, slot| slot.is_some());
        Ok(())
    }

    fn finish(mut self) -> Result<(Vec<Tile>, VectorCounts)> {
        for writer in self.tile_writers.values_mut().flatten() {
            writer.flush()?;
        }
        Ok((self.tile_writers.into_keys().collect(), self.counts))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn indexes_shared_tile_boundaries_and_retains_woodland_holes() {
        let west = Tile::parse("378_5810").unwrap();
        let east = Tile::parse("380_5810").unwrap();
        let parent = std::env::temp_dir().join(format!(
            "riffy-canopy-spools-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let mut spools = Spools::new(parent.clone(), &[west, east]).unwrap();
        spools.index(Kind::Woodland, &json!({
            "type": "Polygon",
            "coordinates": [
                [[379970, 5810000], [380030, 5810000], [380030, 5810060], [379970, 5810060], [379970, 5810000]],
                [[380000, 5810030], [380010, 5810030], [380010, 5810040], [380000, 5810040], [380000, 5810030]]
            ],
        })).unwrap();
        spools
            .index(
                Kind::Tree,
                &json!({
                    "type": "Point", "coordinates": [379999.5, 5810020.5],
                }),
            )
            .unwrap();
        spools.index(Kind::Tree, &Value::Null).unwrap();
        let (_, counts) = spools.finish().unwrap();
        let west = mask_for_tile(&parent, west).unwrap();
        let east = mask_for_tile(&parent, east).unwrap();
        fs::remove_dir_all(parent).unwrap();
        assert_eq!(counts.indexed_geometry_copies, 4);
        assert_eq!(counts.measured_without_geometry, 1);
        assert!(west.measured_near([379997.5, 5810020.5]));
        assert!(east.measured_near([380004.5, 5810020.5]));
        assert!(east.woodland_contains([380016.5, 5810035.5]));
        assert!(!east.woodland_contains([380005.5, 5810035.5]));
        assert!(!east.woodland_contains([380029.5, 5810035.5]));
    }
}

fn read_records<T: serde::de::DeserializeOwned>(
    mut reader: impl BufRead,
    mut visit: impl FnMut(T) -> Result<()>,
) -> Result<()> {
    let mut record = Vec::new();
    loop {
        record.clear();
        let bytes = reader
            .by_ref()
            .take(MAX_RECORD_BYTES + 1)
            .read_until(b'\n', &mut record)?;
        if bytes == 0 {
            break;
        }
        ensure!(
            bytes as u64 <= MAX_RECORD_BYTES,
            "Geometry record exceeds size limit"
        );
        visit(serde_json::from_slice(&record)?)?;
    }
    Ok(())
}

fn mask_for_tile(spools: &Path, tile: Tile) -> Result<Masks> {
    let mut masks = Masks::default();
    let input = BufReader::new(File::open(spools.join(tile.name()))?);
    read_records(input, |(kind, geometry): (Kind, Value)| {
        masks.add(kind, &geometry, tile)
    })
    .with_context(|| format!("Reading geometry for tile {}", tile.name()))?;
    Ok(masks)
}

pub fn export(
    raster_manifest: &Path,
    vector_manifest: &Path,
    osm_directory: &Path,
    terrain: &Path,
    output: &Path,
) -> Result<()> {
    ensure!(
        !output.exists() && fs::symlink_metadata(output).is_err(),
        "Output already exists"
    );
    let name = output
        .file_name()
        .and_then(|name| name.to_str())
        .context("Invalid output name")?;
    let scratch = output.with_file_name(format!(".{name}.{}.part", std::process::id()));
    fs::create_dir(&scratch)?;
    let result = run(
        raster_manifest,
        vector_manifest,
        osm_directory,
        terrain,
        &scratch,
    )
    .and_then(|()| {
        fs::rename(&scratch, output)?;
        Ok(())
    });
    if result.is_err() {
        let _ = fs::remove_dir_all(&scratch);
    }
    result
}

fn run(
    raster_manifest: &Path,
    vector_manifest: &Path,
    osm_directory: &Path,
    terrain_path: &Path,
    scratch: &Path,
) -> Result<()> {
    let (rasters, raster_root) = Manifest::load(raster_manifest)?;
    let (vectors, vector_root) = Manifest::load(vector_manifest)?;
    let [w, s, e, n] = vectors.bounds.0;
    let coverage = [
        w + MEASURED_CLEARANCE,
        s + MEASURED_CLEARANCE,
        e - MEASURED_CLEARANCE,
        n - MEASURED_CLEARANCE,
    ];
    ensure!(
        coverage[0] < coverage[2] && coverage[1] < coverage[3],
        "Missing verified vector halo"
    );

    let report_path = osm_directory.join("coverage.json");
    let woodland_path = osm_directory.join(WOODLAND_FILE);
    let report: OsmCoverage = crate::read_json(&report_path)?;
    ensure!(
        report.format == "berlinfull-native-coverage-1"
            && report.world == "berlinfull"
            && report.crs == CRS
            && report.bbox == Bounds::entire_world().0
            && report.osm_sha256.len() == 64
            && report.osm_sha256.bytes().all(|c| c.is_ascii_hexdigit())
            && !report.osm_source.is_empty()
            && !report.osm_license.is_empty()
            && !report.osm_attribution.is_empty(),
        "Expected the pinned Berlin OSM woodland coverage report",
    );
    let domain = Bounds(coverage);
    let dgm = tiles(&rasters, "DGM1", "DGM1_")?;
    let dom = tiles(&rasters, "bDOM", "")?;
    let paired: Vec<_> = dgm.intersection(&dom).copied().collect();
    ensure!(
        !paired.is_empty(),
        "The raster inventories have no paired tiles"
    );
    let candidates: Vec<_> = paired
        .iter()
        .copied()
        .filter(|tile| domain.overlaps(Bounds(tile.bounds(-(Sampling::FOREST.inset as f64)))))
        .collect();
    let state = scratch.join("spools");
    let mut spools = Spools::new(state.clone(), &candidates)?;
    spools.woodlands_only(&woodland_path)?;
    spools.official_layers(&vectors, &vector_root)?;
    let (wooded, vector_counts) = spools.finish()?;

    let terrain = Terrain::read(terrain_path)?;
    let mut placements = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .has_headers(false)
        .from_path(scratch.join("canopy-placements.tsv"))?;
    placements.write_record(["id", "model", "x", "y", "z", "yaw", "scale", "height"])?;
    let mut rows = Vec::new();
    for tile in &wooded {
        let key = tile.name();
        let masks = mask_for_tile(&state, *tile)?;
        if !masks.has_woodland() {
            continue;
        }
        let (dgm, dgm_file) = archive(&rasters, &raster_root, "DGM1", &format!("DGM1_{key}.zip"))?;
        let (dom, dom_file) = archive(&rasters, &raster_root, "bDOM", &format!("{key}.zip"))?;
        let dgm_raster = Raster::read_zip(&dgm_file, *tile)?;
        let dom_raster = Raster::read_zip(&dom_file, *tile)?;
        let (points, counts) = samples(
            *tile,
            coverage,
            &dom_raster,
            &dgm_raster,
            &masks,
            Sampling::FOREST,
            |x, z| terrain.ground(x, z),
        )?;
        for point in points {
            placements.serialize(point)?;
        }
        println!("{key}: {} woodland canopy candidates", counts.candidates);
        rows.push(Summary {
            tile: key,
            dgm_sha256: dgm.sha256.clone().unwrap(),
            bdom_sha256: dom.sha256.clone().unwrap(),
            dgm_valid_samples: dgm_raster.samples,
            bdom_valid_samples: dom_raster.samples,
            counts,
        });
    }
    placements.flush()?;
    fs::remove_dir_all(state)?;
    let count: usize = rows.iter().map(|row| row.counts.candidates).sum();
    write_json(
        &scratch.join("canopy-provenance.json"),
        &json!({
            "version": 1,
            "kind": "inferred_woodland_candidates",
            "crs": CRS,
            "height_datum": HEIGHT_DATUM,
            "origin": ORIGIN,
            "vector_verified_bounds": coverage,
            "vector_manifest_sha256": sha(vector_manifest)?,
            "raster_manifest_sha256": sha(raster_manifest)?,
            "terrain_sha256": sha(terrain_path)?,
            "placement_sha256": sha(&scratch.join("canopy-placements.tsv"))?,
            "woodland": {
                "osm_source": report.osm_source,
                "osm_pbf_sha256": report.osm_sha256,
                "osm_license": report.osm_license,
                "osm_attribution": report.osm_attribution,
                "projected_woodland_gzip_sha256": sha(&woodland_path)?,
                "coverage_report_sha256": sha(&report_path)?,
                "required_interior_clearance_metres": STRUCTURE_CLEARANCE,
            },
            "grid_metres": Sampling::FOREST.step,
            "grid_sample_inset_metres": Sampling::FOREST.inset,
            "minimum_candidate_spacing_metres": 2 * Sampling::FOREST.inset + 1,
            "maximum_points_per_sq_km": (1_000 / Sampling::FOREST.step).pow(2),
        "minimum_height_metres": MIN_HEIGHT,
        "maximum_height_metres": MAX_HEIGHT,
        "minimum_crown_support_count": SUPPORT_COUNT,
        "minimum_crown_support_fraction": SUPPORT_FRACTION,
            "building_water_clearance_metres": STRUCTURE_CLEARANCE,
            "measured_tree_clearance_metres": MEASURED_CLEARANCE,
            "vector_sources": vector_counts,
            "paired_tiles": paired.len(),
            "unpaired_ground_tiles": dgm.difference(&dom).map(|tile| tile.name()).collect::<Vec<_>>(),
            "unpaired_surface_tiles": dom.difference(&dgm).map(|tile| tile.name()).collect::<Vec<_>>(),
            "outside_vector_coverage": paired.len() - candidates.len(),
            "without_woodland": candidates.len() - rows.len(),
            "placements": count,
            "tiles": rows,
        }),
    )?;
    println!(
        "{count} woodland canopy candidates across {} of {} paired tiles",
        rows.len(),
        paired.len()
    );
    Ok(())
}
