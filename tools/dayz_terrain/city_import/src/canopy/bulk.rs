use super::{
    archive,
    masks::{parse_point, Kind, LAYERS},
    samples, Counts, Masks, Raster, Sampling, Tile, MAX_HEIGHT, MEASURED_CLEARANCE, MIN_HEIGHT,
    STRUCTURE_CLEARANCE, SUPPORT_COUNT, SUPPORT_FRACTION, TILE_WIDTH,
};
use crate::{
    checkpoint::{self, FileStamp, Work},
    fetch::{feature_page, sha, Artifact, Manifest},
    file_in, read_json,
    world::{Terrain, PLACEMENT_TSV_HEADER},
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
const VECTOR_BLOCK_PAGES: usize = 8;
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

#[derive(Default, Deserialize, Serialize)]
struct VectorCounts {
    pages: usize,
    features: BTreeMap<String, usize>,
    measured_without_geometry: usize,
    woodland_features: usize,
    indexed_geometry_copies: usize,
}

impl VectorCounts {
    fn add(&mut self, other: &Self) {
        self.pages += other.pages;
        self.measured_without_geometry += other.measured_without_geometry;
        self.woodland_features += other.woodland_features;
        self.indexed_geometry_copies += other.indexed_geometry_copies;
        for (layer, count) in &other.features {
            *self.features.entry(layer.clone()).or_default() += count;
        }
    }
}

#[derive(Deserialize, Serialize)]
struct Summary {
    tile: String,
    dgm_sha256: String,
    bdom_sha256: String,
    dgm_valid_samples: usize,
    bdom_valid_samples: usize,
    counts: Counts,
}

#[derive(Deserialize, Serialize)]
struct IndexedBlock {
    masks: BTreeMap<String, FileStamp>,
    counts: VectorCounts,
}

struct CachedBlock {
    directory: PathBuf,
    index: IndexedBlock,
}

impl CachedBlock {
    fn load(directory: PathBuf) -> Result<Self> {
        let index = read_json(&directory.join("index.json"))?;
        Ok(Self { directory, index })
    }
}

struct Page<'a> {
    layer: &'static str,
    artifact: &'a Artifact,
    directory: &'a Path,
    layer_total: usize,
}

fn pages<'a>(
    vectors: (&'a Manifest, &'a Path),
    buildings: Option<(&'a Manifest, &'a Path)>,
) -> Result<Vec<Page<'a>>> {
    let mut list = Vec::new();
    for layer in LAYERS {
        let (manifest, root) = if layer == "buildings" {
            buildings.unwrap_or(vectors)
        } else {
            vectors
        };
        let source = manifest
            .sources
            .get(layer)
            .with_context(|| format!("Missing downloaded WFS layer {layer}"))?;
        let expected = source
            .expected_features
            .context("WFS inventory lacks the final feature count")?;
        ensure!(
            !source.artifacts.is_empty()
                && source
                    .artifacts
                    .iter()
                    .map(|asset| asset.feature_count.unwrap_or(0))
                    .sum::<usize>()
                    == expected,
            "Incomplete downloaded WFS layer {layer}"
        );
        for artifact in &source.artifacts {
            ensure!(
                !artifact.path.is_empty()
                    && artifact.sha256.is_some()
                    && artifact.size.is_some()
                    && artifact.feature_count.is_some(),
                "Unverified WFS page in {layer}"
            );
            list.push(Page {
                layer,
                artifact,
                directory: root,
                layer_total: expected,
            });
        }
    }
    Ok(list)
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
        Some("LineString") => 1,
        Some("Polygon" | "MultiLineString") => 2,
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
        if geometry["type"] == "GeometryCollection" {
            let parts = geometry["geometries"]
                .as_array()
                .context("Missing geometry collection members")?;
            ensure!(!parts.is_empty(), "Empty geometry collection");
            for part in parts {
                self.index(kind, part)?;
            }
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

    fn official_pages(&mut self, pages: &[Page<'_>]) -> Result<()> {
        for Page {
            layer,
            artifact,
            directory,
            layer_total,
        } in pages
        {
            let path = file_in(directory, &artifact.path)?;
            ensure!(
                Some(fs::metadata(&path)?.len()) == artifact.size
                    && Some(sha(&path)?) == artifact.sha256,
                "WFS page changed: {}",
                path.display()
            );
            let page = feature_page(&path)?;
            let features = page["features"].as_array().unwrap();
            ensure!(
                page["numberMatched"].as_u64() == Some(*layer_total as u64)
                    && artifact.feature_count == Some(features.len()),
                "Invalid feature count in {}",
                artifact.path
            );
            self.counts.pages += 1;
            for feature in features {
                self.index(Kind::vector_layer(layer), &feature["geometry"])
                    .with_context(|| format!("{layer} geometry {}", feature["id"]))?;
            }
            *self.counts.features.entry((*layer).to_owned()).or_default() += features.len();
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
        Ok(())
    }

    fn finish(self) -> Result<IndexedBlock> {
        let mut masks = BTreeMap::new();
        for (tile, writer) in self.tile_writers {
            if let Some(mut writer) = writer {
                writer.flush()?;
                let name = tile.name();
                let stamp = FileStamp::seal(&self.directory.join(&name))?;
                masks.insert(name, stamp);
            }
        }
        Ok(IndexedBlock {
            masks,
            counts: self.counts,
        })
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
        let block = spools.finish().unwrap();
        let mut west_masks = Masks::default();
        let mut east_masks = Masks::default();
        read_mask(&mut west_masks, &parent, &block, west).unwrap();
        read_mask(&mut east_masks, &parent, &block, east).unwrap();
        fs::remove_dir_all(parent).unwrap();
        assert_eq!(block.counts.indexed_geometry_copies, 4);
        assert_eq!(block.counts.measured_without_geometry, 1);
        assert!(west_masks.measured_near([379997.5, 5810020.5]));
        assert!(east_masks.measured_near([380004.5, 5810020.5]));
        assert!(east_masks.woodland_contains([380016.5, 5810035.5]));
        assert!(!east_masks.woodland_contains([380005.5, 5810035.5]));
        assert!(!east_masks.woodland_contains([380029.5, 5810035.5]));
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

fn read_mask(masks: &mut Masks, spools: &Path, block: &IndexedBlock, tile: Tile) -> Result<()> {
    let name = tile.name();
    let Some(stamp) = block.masks.get(&name) else {
        return Ok(());
    };
    let path = spools.join(&name);
    stamp.verify(&path)?;
    let input = BufReader::new(File::open(path)?);
    read_records(input, |(kind, geometry): (Kind, Value)| {
        masks.add(kind, &geometry, tile)
    })
    .with_context(|| format!("Reading geometry for tile {name}"))
}

struct Options {
    buildings: Option<PathBuf>,
    vector_limit: usize,
    tile_limit: usize,
}

impl Options {
    fn parse(mut args: &[String]) -> Result<Self> {
        let mut result = Self {
            buildings: None,
            vector_limit: usize::MAX,
            tile_limit: usize::MAX,
        };
        while let [flag, value, rest @ ..] = args {
            match flag.as_str() {
                "--buildings" => result.buildings = Some(value.into()),
                "--max-vector-blocks" => {
                    result.vector_limit = value.parse().context("Expected a vector block count")?
                }
                "--max-tiles" => {
                    result.tile_limit = value.parse().context("Expected a raster tile count")?
                }
                _ => bail!("Unknown canopy option {flag}"),
            }
            args = rest;
        }
        ensure!(args.is_empty(), "Missing canopy option value");
        Ok(result)
    }
}

pub fn export(
    raster_manifest: &Path,
    vector_manifest: &Path,
    osm_directory: &Path,
    terrain_path: &Path,
    output: &Path,
    args: &[String],
) -> Result<()> {
    let options = Options::parse(args)?;
    let (rasters, raster_root) = Manifest::load(raster_manifest)?;
    let (vectors, vector_root) = Manifest::load(vector_manifest)?;
    let buildings = options
        .buildings
        .as_deref()
        .map(Manifest::load)
        .transpose()?;
    let buildings_input = buildings
        .as_ref()
        .map(|(manifest, directory)| (manifest, directory.as_path()));
    let [mut w, mut s, mut e, mut n] = vectors.bounds.0;
    if let Some((manifest, _)) = buildings_input {
        let [bw, bs, be, bn] = manifest.bounds.0;
        [w, s, e, n] = [w.max(bw), s.max(bs), e.min(be), n.min(bn)];
    }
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
    let pages = pages((&vectors, &vector_root), buildings_input)?;
    let inputs = json!({
        "kind": "Berlin woodland checkpoint",
        "algorithm_sha256": checkpoint::algorithm(&[
            include_bytes!("bulk.rs"), include_bytes!("masks.rs"), include_bytes!("raster.rs"),
            include_bytes!("../canopy.rs"), include_bytes!("../world.rs"), include_bytes!("../checkpoint.rs"),
        ]),
        "raster_manifest_sha256": sha(raster_manifest)?,
        "vector_manifest_sha256": sha(vector_manifest)?,
        "building_manifest_sha256": options.buildings.as_deref().map(sha).transpose()?,
        "coverage_report_sha256": sha(&report_path)?,
        "woodland_gzip_sha256": sha(&woodland_path)?,
        "terrain_sha256": sha(terrain_path)?,
    });
    let work = Work::open(output, &inputs)?;
    let woods_path = match work.existing("woodland")? {
        Some(path) => path,
        None => work.stage("woodland", |pending| {
            let mut spools = Spools::new(pending.join("masks"), &candidates)?;
            spools.woodlands_only(&woodland_path)?;
            write_json(&pending.join("index.json"), &spools.finish()?)
        })?,
    };
    let woods = CachedBlock::load(woods_path)?;
    let wooded = woods
        .index
        .masks
        .keys()
        .map(|key| Tile::parse(key))
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        wooded
            .iter()
            .all(|tile| candidates.binary_search(tile).is_ok()),
        "Woodland checkpoint contains out-of-scope tiles"
    );
    let mut vector_counts = VectorCounts::default();
    vector_counts.add(&woods.index.counts);
    let mut blocks = Vec::new();
    let mut vector_steps = 0;
    for (number, page_group) in pages.chunks(VECTOR_BLOCK_PAGES).enumerate() {
        let name = format!("vectors-{number:04}");
        let path = match work.existing(&name)? {
            Some(path) => path,
            None if vector_steps >= options.vector_limit => {
                println!(
                    "Checkpoint saved after {number}/{} vector blocks, no raster decoded",
                    pages.len().div_ceil(VECTOR_BLOCK_PAGES)
                );
                return Ok(());
            }
            None => {
                vector_steps += 1;
                let path = work.stage(&name, |pending| {
                    let mut spools = Spools::new(pending.join("masks"), &wooded)?;
                    spools.official_pages(page_group)?;
                    write_json(&pending.join("index.json"), &spools.finish()?)
                })?;
                println!(
                    "Committed vector block {} ({} source pages)",
                    number + 1,
                    page_group.len()
                );
                path
            }
        };
        let block = CachedBlock::load(path)?;
        let mut expected = BTreeMap::<String, usize>::new();
        for page in page_group {
            *expected.entry(page.layer.to_owned()).or_default() +=
                page.artifact.feature_count.unwrap();
        }
        ensure!(
            block.index.counts.pages == page_group.len()
                && block.index.counts.features == expected
                && block
                    .index
                    .masks
                    .keys()
                    .all(|name| woods.index.masks.contains_key(name)),
            "Vector checkpoint does not match planned scope or source pages"
        );
        vector_counts.add(&block.index.counts);
        blocks.push(block);
    }

    let mut tile_steps = 0;
    let mut completed = Vec::new();
    let mut terrain = None;
    for (number, tile) in wooded.iter().copied().enumerate() {
        let key = tile.name();
        let name = format!("tile-{key}");
        let path = match work.existing(&name)? {
            Some(path) => path,
            None if tile_steps >= options.tile_limit => {
                println!(
                    "Checkpoint saved after {number}/{} woodland tiles",
                    wooded.len()
                );
                return Ok(());
            }
            None => {
                tile_steps += 1;
                if terrain.is_none() {
                    let source = Terrain::read(terrain_path)?;
                    ensure!(
                        inputs["terrain_sha256"] == source.sha256(),
                        "Source WRP changed during the canopy run"
                    );
                    terrain = Some(source);
                }
                work.stage(&name, |pending| {
                    let mut masks = Masks::default();
                    for block in std::iter::once(&woods).chain(&blocks) {
                        read_mask(
                            &mut masks,
                            &block.directory.join("masks"),
                            &block.index,
                            tile,
                        )?;
                    }
                    let result = if masks.has_woodland() {
                        Some(write_tile(
                            tile,
                            coverage,
                            &rasters,
                            &raster_root,
                            terrain.as_ref().unwrap(),
                            &masks,
                            pending,
                        )?)
                    } else {
                        None
                    };
                    write_json(&pending.join("tile.json"), &result)
                })?
            }
        };
        if let Some(tile) = read_json::<Option<FinishedTile>>(&path.join("tile.json"))? {
            ensure!(
                tile.summary.tile == key,
                "Checkpoint tile ID differs from source tile"
            );
            completed.push((path, tile));
        }
    }
    let count = completed
        .iter()
        .map(|(_, tile)| tile.summary.counts.candidates)
        .sum::<usize>();
    let rows = completed
        .iter()
        .map(|(_, tile)| &tile.summary)
        .collect::<Vec<_>>();
    let finalize = |pending: &Path| -> Result<()> {
        let table = pending.join("canopy-placements.tsv");
        let mut writer = BufWriter::new(File::create_new(&table)?);
        let header = PLACEMENT_TSV_HEADER.join("\t");
        writeln!(writer, "{header}")?;
        for (path, tile) in &completed {
            let table = path.join("placements.tsv");
            tile.table.verify(&table)?;
            let mut source = BufReader::new(File::open(table)?);
            let mut first = String::new();
            source.read_line(&mut first)?;
            ensure!(
                first.trim_end_matches(['\r', '\n']) == header,
                "Unexpected resumed TSV header"
            );
            std::io::copy(&mut source, &mut writer)?;
        }
        writer.flush()?;
        write_json(
            &pending.join("canopy-provenance.json"),
            &json!({
                "version": 1,
                "kind": "inferred_woodland_candidates",
                "crs": CRS,
                "height_datum": HEIGHT_DATUM,
                "origin": ORIGIN,
                "vector_verified_bounds": coverage,
                "vector_manifest_sha256": inputs["vector_manifest_sha256"],
                "building_manifest_sha256": inputs["building_manifest_sha256"],
                "raster_manifest_sha256": inputs["raster_manifest_sha256"],
                "terrain_sha256": inputs["terrain_sha256"],
                "algorithm_sha256": inputs["algorithm_sha256"],
                "placement_sha256": sha(&table)?,
                "woodland": {
                    "osm_source": report.osm_source,
                    "osm_pbf_sha256": report.osm_sha256,
                    "osm_license": report.osm_license,
                    "osm_attribution": report.osm_attribution,
                    "projected_woodland_gzip_sha256": inputs["woodland_gzip_sha256"],
                    "coverage_report_sha256": inputs["coverage_report_sha256"],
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
        )
    };
    let staged = match work.existing("release")? {
        Some(path) => {
            let receipt: Value = read_json(&path.join("canopy-provenance.json"))?;
            ensure!(
                receipt["algorithm_sha256"] == inputs["algorithm_sha256"]
                    && receipt["terrain_sha256"] == inputs["terrain_sha256"]
                    && receipt["placement_sha256"] == sha(&path.join("canopy-placements.tsv"))?,
                "Staged woodland release changed before publication"
            );
            path
        }
        None => work.stage("release", finalize)?,
    };
    work.publish(&staged, output)?;
    println!(
        "{count} woodland canopy candidates across {} of {} paired tiles",
        rows.len(),
        paired.len()
    );
    Ok(())
}

#[derive(Deserialize, Serialize)]
struct FinishedTile {
    summary: Summary,
    table: FileStamp,
}

fn write_tile(
    tile: Tile,
    coverage: [f64; 4],
    rasters: &Manifest,
    root: &Path,
    terrain: &Terrain,
    masks: &Masks,
    output: &Path,
) -> Result<FinishedTile> {
    let key = tile.name();
    let (dgm, dgm_file) = archive(rasters, root, "DGM1", &format!("DGM1_{key}.zip"))?;
    let (dom, dom_file) = archive(rasters, root, "bDOM", &format!("{key}.zip"))?;
    let ground = Raster::read_zip(&dgm_file, tile)?;
    let surface = Raster::read_zip(&dom_file, tile)?;
    let (points, counts) = samples(
        tile,
        coverage,
        &surface,
        &ground,
        masks,
        Sampling::FOREST,
        |x, z| terrain.ground(x, z),
    )?;
    let path = output.join("placements.tsv");
    let mut placements = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .has_headers(false)
        .from_path(&path)?;
    placements.write_record(PLACEMENT_TSV_HEADER)?;
    for point in points {
        placements.serialize(point)?;
    }
    placements.flush()?;
    println!("{key}: {} woodland canopy candidates", counts.candidates);
    Ok(FinishedTile {
        summary: Summary {
            tile: key,
            dgm_sha256: dgm.sha256.clone().unwrap(),
            bdom_sha256: dom.sha256.clone().unwrap(),
            dgm_valid_samples: ground.samples,
            bdom_valid_samples: surface.samples,
            counts,
        },
        table: FileStamp::seal(&path)?,
    })
}
