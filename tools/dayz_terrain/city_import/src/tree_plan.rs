use crate::{
    fetch::{sha, Manifest},
    file_in, read_json,
    trees::{visit_surveyed, LEAFY},
    world::{Placement, Terrain},
    write_json, CRS, ORIGIN, WORLD_SIZE,
};
use anyhow::{ensure, Context, Result};
use roads::{RoadIndex, MAX_BUFFER};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs::{self, File};
use std::path::Path;

mod roads;
mod stock;

const REPLACEMENT_MEASURED: f64 = 7.0;
const REPLACEMENT_FOREST: f64 = 17.0;
const GRID_METRES: f64 = 64.0;
const TREES_FOLDER: &str = "reconciled-trees";

type Point = [f64; 2];
type Cell = (i32, i32);

fn cell([x, z]: Point) -> Cell {
    (
        (x / GRID_METRES).floor() as i32,
        (z / GRID_METRES).floor() as i32,
    )
}

#[derive(Default)]
struct Points(HashMap<Cell, Vec<Point>>);

impl Points {
    fn add(&mut self, point: Point) {
        self.0.entry(cell(point)).or_default().push(point);
    }

    fn near(&self, point: Point, radius: f64) -> bool {
        let [x, z] = point;
        let first = cell([x - radius, z - radius]);
        let last = cell([x + radius, z + radius]);
        (first.0..=last.0).any(|i| {
            (first.1..=last.1).any(|j| {
                self.0.get(&(i, j)).is_some_and(|points| {
                    points.iter().any(|other| {
                        (x - other[0]).powi(2) + (z - other[1]).powi(2) <= radius.powi(2)
                    })
                })
            })
        })
    }
}

fn covers([west, south, east, north]: [f64; 4], [x, z]: Point) -> bool {
    (west..=east).contains(&x) && (south..=north).contains(&z)
}

#[derive(Default, Serialize)]
struct Counts {
    surveyed: usize,
    duplicate_surveyed: usize,
    surveyed_without_usable_position: usize,
    surveyed_with_road_conflict: usize,
    surveyed_outside_verified_road_coverage: usize,
    woodland_candidates: usize,
    woodland_excluded_by_measured_tree: usize,
    woodland_excluded_by_road: usize,
    woodland_outside_verified_road_coverage: usize,
    woodland_accepted: usize,
    known_stock_records: usize,
    proven_stock_positions: usize,
    stock_removed_for_surveyed: usize,
    stock_removed_for_woodland: usize,
    stock_removed_for_surface_road: usize,
    stock_matches_already_removed_by_base: usize,
}

#[derive(Deserialize)]
struct ForestProvenance {
    version: u8,
    kind: String,
    crs: String,
    origin: [f64; 2],
    terrain_sha256: String,
    placement_sha256: String,
    vector_verified_bounds: [f64; 4],
    grid_metres: usize,
    placements: usize,
}

fn tree_tsv(path: &Path) -> Result<csv::Writer<File>> {
    let mut out = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .has_headers(false)
        .from_path(path)?;
    out.write_record(["id", "model", "x", "y", "z", "yaw", "scale", "height"])?;
    Ok(out)
}

fn surveyed(
    manifest: &Manifest,
    directory: &Path,
    terrain: &Terrain,
    roads: &RoadIndex,
    road_coverage: [f64; 4],
    output: &Path,
    counts: &mut Counts,
) -> Result<Points> {
    let mut exact = HashSet::new();
    let mut locations = Points::default();
    let mut trees = tree_tsv(&output.join("surveyed.tsv"))?;
    let mut conflicts = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .has_headers(false)
        .from_path(output.join("surveyed-road-conflicts.tsv"))?;
    conflicts.write_record([
        "tree_id",
        "x",
        "z",
        "road_id",
        "distance_metres",
        "corridor_metres",
    ])?;
    visit_surveyed(manifest, directory, terrain, |tree| {
        let Some(tree) = tree else {
            counts.surveyed_without_usable_position += 1;
            return Ok(());
        };
        let point = [tree.x, tree.z];
        if !exact.insert((tree.x.to_bits(), tree.z.to_bits())) {
            counts.duplicate_surveyed += 1;
            return Ok(());
        }
        if !covers(road_coverage, point) {
            counts.surveyed_outside_verified_road_coverage += 1;
        }
        if let Some(hit) = roads.near(point) {
            counts.surveyed_with_road_conflict += 1;
            conflicts.serialize((&tree.id, tree.x, tree.z, hit.id, hit.distance, hit.width))?;
        }
        trees.serialize(&tree)?;
        locations.add(point);
        counts.surveyed += 1;
        Ok(())
    })?;
    trees.flush()?;
    conflicts.flush()?;
    Ok(locations)
}

struct Woodland {
    locations: Points,
    receipt: Value,
}

fn woodland(
    source: Option<&Path>,
    checked_terrain: (&Terrain, &str),
    surveyed: &Points,
    roads: &RoadIndex,
    road_coverage: [f64; 4],
    output: &Path,
    counts: &mut Counts,
) -> Result<Woodland> {
    let (terrain, terrain_sha256) = checked_terrain;
    let mut locations = Points::default();
    let mut trees = tree_tsv(&output.join("woodland.tsv"))?;
    let receipt = if let Some(source) = source {
        let receipt = source.join("canopy-provenance.json");
        let table = source.join("canopy-placements.tsv");
        let provenance: ForestProvenance = read_json(&receipt)?;
        ensure!(
            provenance.version == 1
                && provenance.kind == "inferred_woodland_candidates"
                && provenance.crs == CRS
                && provenance.origin == ORIGIN
                && provenance.terrain_sha256 == terrain_sha256
                && provenance.grid_metres == 25
                && provenance.placement_sha256 == sha(&table)?,
            "Expected checked woodland canopy placements for this exact source WRP",
        );
        let mut reader = csv::ReaderBuilder::new()
            .delimiter(b'\t')
            .from_path(&table)?;
        for tree in reader.deserialize::<Placement>() {
            let mut tree = tree?;
            let point = [tree.x, tree.z];
            ensure!(
                tree.id.starts_with("canopy-")
                    && tree.model == LEAFY
                    && (0.0..WORLD_SIZE).contains(&tree.x)
                    && (0.0..WORLD_SIZE).contains(&tree.z)
                    && covers(
                        provenance.vector_verified_bounds,
                        [tree.x + ORIGIN[0], tree.z + ORIGIN[1]]
                    ),
                "Woodland placement {} lies outside its verified source",
                tree.id,
            );
            counts.woodland_candidates += 1;
            if !covers(road_coverage, point) {
                counts.woodland_outside_verified_road_coverage += 1;
            } else if surveyed.near(point, REPLACEMENT_MEASURED) {
                counts.woodland_excluded_by_measured_tree += 1;
            } else if roads.near(point).is_some() {
                counts.woodland_excluded_by_road += 1;
            } else {
                tree.y = terrain.ground(tree.x, tree.z)?;
                trees.serialize(&tree)?;
                locations.add(point);
                counts.woodland_accepted += 1;
            }
        }
        ensure!(
            provenance.placements == counts.woodland_candidates,
            "Woodland provenance reports a different placement count"
        );
        json!({
            "canopy_provenance_sha256": sha(&receipt)?,
            "canopy_placements_sha256": provenance.placement_sha256,
        })
    } else {
        Value::Null
    };
    trees.flush()?;
    Ok(Woodland { locations, receipt })
}

fn stock_removals(
    catalog: &stock::Catalog,
    terrain: &Terrain,
    surveyed: &Points,
    woodland: &Points,
    roads: &RoadIndex,
    road_coverage: [f64; 4],
    output: &Path,
    counts: &mut Counts,
) -> Result<Vec<u32>> {
    let mut removed = Vec::new();
    let mut seen = HashSet::new();
    let mut table = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .has_headers(false)
        .from_path(output.join("stock-removals.tsv"))?;
    table.write_record(["object_id", "model", "x", "z", "reason"])?;
    counts.known_stock_records = catalog.count();
    terrain.placements(|id, path, raw| {
        let Some((key, point)) = catalog.identify(path, raw)? else {
            return Ok(());
        };
        ensure!(
            seen.insert(key),
            "Ambiguous repeated WRP stock-tree fingerprint at object {id}"
        );
        let reason = if surveyed.near(point, REPLACEMENT_MEASURED) {
            counts.stock_removed_for_surveyed += 1;
            "surveyed_replacement"
        } else if covers(road_coverage, point) && roads.near(point).is_some() {
            counts.stock_removed_for_surface_road += 1;
            "surface_road_clearance"
        } else if woodland.near(point, REPLACEMENT_FOREST) {
            counts.stock_removed_for_woodland += 1;
            "woodland_replacement"
        } else {
            return Ok(());
        };
        table.serialize((id, path, point[0], point[1], reason))?;
        removed.push(id);
        Ok(())
    })?;
    counts.proven_stock_positions = seen.len();
    ensure!(
        counts.proven_stock_positions > 0,
        "Stock tree catalog does not match this WRP"
    );
    table.flush()?;
    Ok(removed)
}

fn base_plan(path: Option<&Path>, source_sha256: &str, output: &Path) -> Result<Value> {
    let Some(path) = path else {
        return Ok(json!({"version": 1, "remove_ids": [], "placements": []}));
    };
    let plan: Value = read_json(path)?;
    ensure!(
        plan["version"] == 1 && plan.get("tree_reconciliation").is_none(),
        "Expected an unreconciled WRP compose plan"
    );
    if let Some(source) = plan.get("source_wrp_sha256") {
        ensure!(
            source.as_str() == Some(source_sha256),
            "Base plan belongs to another WRP"
        );
    }
    let root = path.parent().context("Base WRP plan has no parent")?;
    for placement in plan["placements"]
        .as_array()
        .context("Missing base plan placement list")?
    {
        let relative = placement
            .as_str()
            .context("Expected base placement path string")?;
        ensure!(
            relative.split('/').next() != Some(TREES_FOLDER),
            "Base plan path conflicts with tree output"
        );
        let original = file_in(root, relative)?;
        let copy = file_in(output, relative)?;
        fs::create_dir_all(copy.parent().context("Copied placement has no parent")?)?;
        ensure!(!copy.exists(), "Duplicate base placement path {relative}");
        fs::copy(original, copy)?;
    }
    Ok(plan)
}

fn optional(path: &Path) -> Option<&Path> {
    (path != Path::new("-")).then_some(path)
}

pub fn export(
    sources: &Path,
    terrain: &Path,
    placeholders: &Path,
    canopy: &Path,
    base: &Path,
    output: &Path,
) -> Result<()> {
    ensure!(
        fs::symlink_metadata(output).is_err(),
        "Output tree plan already exists"
    );
    let name = output
        .file_name()
        .and_then(|name| name.to_str())
        .context("Invalid output plan name")?;
    let scratch = output.with_file_name(format!(".{name}.{}.part", std::process::id()));
    fs::create_dir(&scratch)?;
    let result = run(
        sources,
        terrain,
        placeholders,
        optional(canopy),
        optional(base),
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
    sources: &Path,
    terrain_path: &Path,
    placeholders: &Path,
    canopy: Option<&Path>,
    base: Option<&Path>,
    scratch: &Path,
) -> Result<()> {
    let terrain = Terrain::read(terrain_path)?;
    let terrain_sha256 = terrain.sha256();
    let mut plan = base_plan(base, &terrain_sha256, scratch)?;
    let out = scratch.join(TREES_FOLDER);
    fs::create_dir(&out)?;

    let (manifest, root) = Manifest::load(sources)?;
    let roads = RoadIndex::read(&manifest, &root)?;
    let [w, s, e, n] = manifest.bounds.0;
    let road_coverage = [
        w - ORIGIN[0] + MAX_BUFFER,
        s - ORIGIN[1] + MAX_BUFFER,
        e - ORIGIN[0] - MAX_BUFFER,
        n - ORIGIN[1] - MAX_BUFFER,
    ];
    ensure!(
        road_coverage[0] < road_coverage[2] && road_coverage[1] < road_coverage[3],
        "Official road query has no interior coverage after the road buffer"
    );
    let mut counts = Counts::default();
    let surveyed = surveyed(
        &manifest,
        &root,
        &terrain,
        &roads,
        road_coverage,
        &out,
        &mut counts,
    )?;
    let forest = woodland(
        canopy,
        (&terrain, &terrain_sha256),
        &surveyed,
        &roads,
        road_coverage,
        &out,
        &mut counts,
    )?;
    let stock = stock::Catalog::read(placeholders)?;
    let removed = stock_removals(
        &stock,
        &terrain,
        &surveyed,
        &forest.locations,
        &roads,
        road_coverage,
        &out,
        &mut counts,
    )?;

    let base_removals: Vec<u32> = match plan.get("remove_ids") {
        Some(value) => {
            serde_json::from_value(value.clone()).context("Invalid base plan removal IDs")?
        }
        None => Vec::new(),
    };
    let mut removals: BTreeSet<_> = base_removals.iter().copied().collect();
    ensure!(
        base_removals.len() == removals.len(),
        "Duplicate base plan removal IDs"
    );
    for id in removed {
        if !removals.insert(id) {
            counts.stock_matches_already_removed_by_base += 1;
        }
    }
    let placed = plan["placements"]
        .as_array_mut()
        .context("Invalid plan placement arrays")?;
    placed.push(json!(format!("{TREES_FOLDER}/surveyed.tsv")));
    placed.push(json!(format!("{TREES_FOLDER}/woodland.tsv")));
    plan["remove_ids"] = json!(removals);
    plan["source_wrp_sha256"] = json!(terrain_sha256);

    let files = [
        "surveyed.tsv",
        "surveyed-road-conflicts.tsv",
        "woodland.tsv",
        "stock-removals.tsv",
    ];
    let hashes: Vec<_> = files
        .iter()
        .map(|name| -> Result<_> {
            Ok(json!({ "path": format!("{TREES_FOLDER}/{name}"), "sha256": sha(&out.join(name))? }))
        })
        .collect::<Result<_>>()?;
    let receipt = json!({
        "version": 1,
        "source_wrp_sha256": terrain_sha256,
        "official_source_manifest_sha256": sha(sources)?,
        "original_stock_tree_list_sha256": sha(placeholders)?,
        "base_plan_sha256": base.map(sha).transpose()?,
        "woodland_sources": forest.receipt,
        "road_geometry": {
            "authority": "Geoportal Berlin Detailnetz c_strassenabschnitte",
            "effective_coverage_world_xz": road_coverage,
            "level": 0,
            "class_buffer_metres": {"I_II_AUBA": 8, "III": 5.5, "IV": 4.5, "V": 3.5, "unclassified": 5, "FUWE_VWEG": 2, "PARK_PLAT_PSTR": 3},
            "counts": roads.counts,
        },
        "replacement_metres": {"surveyed": REPLACEMENT_MEASURED, "woodland": REPLACEMENT_FOREST},
        "counts": counts,
        "artifacts": hashes,
    });
    let receipt_path = out.join("provenance.json");
    write_json(&receipt_path, &receipt)?;
    plan["tree_reconciliation"] = json!({
        "path": format!("{TREES_FOLDER}/provenance.json"),
        "sha256": sha(&receipt_path)?,
    });
    write_json(&scratch.join("import-plan.json"), &plan)?;
    println!(
        "{} surveyed trees, {} flagged road conflicts, {} woodland trees, {} newly replaced or cleared stock trees",
        counts.surveyed,
        counts.surveyed_with_road_conflict,
        counts.woodland_accepted,
        removals.len() - base_removals.len(),
    );
    Ok(())
}
