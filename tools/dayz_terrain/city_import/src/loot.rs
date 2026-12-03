use crate::{fetch::sha, write_json, WORLD_SIZE};
use anyhow::{ensure, Context, Result};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};
use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader};
use std::path::Path;

const MAX_ANCHORS: usize = 600_000;
const MAX_MANIFEST_BYTES: u64 = 128 * 1024 * 1024;
const MAX_ANCHORS_PER_CELL: usize = 2048;

const STOCK_LOOT: &[&str] = &[
    "BandageDressing",
    "DisinfectantAlcohol",
    "TetracyclineAntibiotics",
    "PurificationTablets",
    "WaterBottle",
    "SodaCan_Cola",
    "TacticalBaconCan",
    "PeachesCan",
    "HuntingKnife",
    "KitchenKnife",
    "Matchbox",
    "Rag",
    "Compass",
    "Roadflare",
];

#[derive(Deserialize, Serialize)]
struct Anchor {
    id: String,
    #[serde(skip_serializing)]
    building_id: String,
    x: f64,
    y: f64,
    z: f64,
    item: String,
}

#[derive(Serialize)]
struct Catalog {
    version: u8,
    terrain_sha256: String,
    anchors: Vec<Anchor>,
}

fn cell(anchor: &Anchor) -> (u32, u32) {
    // The relay and DayZ use single-precision positions, including at a cell edge.
    (
        (anchor.x as f32 / 100.0).floor() as u32,
        (anchor.z as f32 / 100.0).floor() as u32,
    )
}

fn write_cell_catalog(output: &Path, catalog: &Catalog) -> Result<()> {
    let staging = output.with_extension("sqlite3.part");
    let staging_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&staging)
        .with_context(|| format!("Creating {}", staging.display()))?;
    drop(staging_file);
    let result = (|| -> Result<()> {
        let mut db = Connection::open(&staging)?;
        let transaction = db.transaction()?;
        transaction.execute_batch(
            "CREATE TABLE catalog (id INTEGER PRIMARY KEY CHECK(id = 1), version INTEGER NOT NULL,
                terrain_sha256 TEXT NOT NULL, anchor_count INTEGER NOT NULL) STRICT;
             CREATE TABLE anchors (rank INTEGER PRIMARY KEY, point_id TEXT NOT NULL UNIQUE,
                cell_x INTEGER NOT NULL, cell_z INTEGER NOT NULL,
                x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL, item TEXT NOT NULL) STRICT;",
        )?;
        transaction.execute(
            "INSERT INTO catalog VALUES (1, 2, ?1, ?2)",
            params![catalog.terrain_sha256, catalog.anchors.len()],
        )?;
        {
            let mut statement = transaction
                .prepare("INSERT INTO anchors VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)")?;
            for (rank, anchor) in catalog.anchors.iter().enumerate() {
                let (cell_x, cell_z) = cell(anchor);
                statement.execute(params![
                    rank,
                    anchor.id,
                    cell_x,
                    cell_z,
                    anchor.x,
                    anchor.y,
                    anchor.z,
                    anchor.item
                ])?;
            }
        }
        transaction
            .execute_batch("CREATE INDEX anchors_by_cell ON anchors (cell_x, cell_z, rank);")?;
        transaction.commit()?;
        db.close().map_err(|(_, error)| error)?;
        ensure!(
            fs::metadata(&staging)?.len() <= MAX_MANIFEST_BYTES,
            "Loot catalog exceeds the relay size limit"
        );
        fs::hard_link(&staging, output)
            .with_context(|| format!("Creating {}", output.display()))?;
        Ok(())
    })();
    let cleanup = fs::remove_file(&staging);
    result?;
    cleanup?;
    Ok(())
}

#[derive(Deserialize, Serialize)]
pub(crate) struct ProposedLoot {
    pub world: String,
    pub buildings: Vec<ProposedBuilding>,
}

#[derive(Deserialize, Serialize)]
pub(crate) struct ProposedBuilding {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub model: String,
    #[serde(rename = "dayzXYZ", default)]
    pub position: [f64; 3],
    pub interior: ProposedInterior,
}

#[derive(Deserialize, Serialize)]
pub(crate) struct ProposedInterior {
    #[serde(rename = "lootSlots", default)]
    pub slots: Vec<ProposedSlot>,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub(crate) struct ProposedSlot {
    pub id: String,
    #[serde(rename = "dayzXYZ")]
    pub position: [f64; 3],
}

pub type VerifiedPoints = BTreeMap<String, (String, f64, f64, f64)>;

pub(crate) fn checked_points(
    proposal: &ProposedLoot,
    log: &Path,
    terrain_sha: &str,
) -> Result<VerifiedPoints> {
    ensure!(
        proposal.world == "berlinfull",
        "Expected BerlinFull loot candidates"
    );
    let proposed_ids: HashSet<_> = proposal
        .buildings
        .iter()
        .flat_map(|building| building.interior.slots.iter().map(|slot| slot.id.as_str()))
        .collect();
    let mut matched_terrain = false;
    let mut saw_pass = false;
    let mut classes = HashSet::new();
    let mut evidence = BTreeMap::new();
    for line in BufReader::new(File::open(log)?).lines() {
        let line = line?;
        if let Some(fields) = line.split_once("[Berlin Survival] Starting world=berlinfull ") {
            ensure!(!matched_terrain, "Use a log from one native session");
            let expected = fields
                .1
                .split_whitespace()
                .find_map(|field| field.strip_prefix("terrain_sha256="));
            ensure!(
                expected == Some(terrain_sha),
                "Native probe uses a different signed terrain"
            );
            matched_terrain = true;
        }
        if let Some(result) = line.split_once("[Berlin Survey Structures] ") {
            ensure!(
                matched_terrain,
                "The log is missing the signed terrain checksum"
            );
            let result = result.1;
            ensure!(
                !result.starts_with("FAIL"),
                "The native geometry probe failed"
            );
            if result == "PASS" {
                saw_pass = true;
            } else if let Some(building) = result.strip_prefix("building=") {
                classes.insert(
                    building
                        .split_whitespace()
                        .next()
                        .context("Missing native building class")?
                        .to_owned(),
                );
            } else if let Some(point) = result.strip_prefix("point=") {
                let mut fields = point.split_ascii_whitespace();
                let id = fields.next().context("Missing native point ID")?;
                if !proposed_ids.contains(id) {
                    continue;
                }
                let row: BTreeMap<_, _> = fields.filter_map(|part| part.split_once('=')).collect();
                if row.get("pass") == Some(&"1") {
                    let position = |field: &str| -> Result<f64> {
                        Ok(row
                            .get(field)
                            .with_context(|| format!("Missing native {field} at {id}"))?
                            .parse()?)
                    };
                    ensure!(
                        evidence
                            .insert(
                                id.to_owned(),
                                [position("x")?, position("roadway")?, position("z")?]
                            )
                            .is_none(),
                        "Repeated native probe point {id}"
                    );
                }
            }
        }
    }
    ensure!(
        matched_terrain && saw_pass,
        "The native geometry probe did not pass"
    );
    let mut points = BTreeMap::new();
    for building in &proposal.buildings {
        if building.interior.slots.is_empty() {
            continue;
        }
        ensure!(
            valid_key(&building.id) && classes.contains(&format!("Land_{}", building.name)),
            "The native probe did not load {}",
            building.name
        );
        for slot in &building.interior.slots {
            let [x, y, z] = slot.position;
            let found = evidence
                .get(&slot.id)
                .with_context(|| format!("No verified roadway point for {}", slot.id))?;
            // The mission probes the floor 5 cm below the intended item position.
            ensure!(
                valid_key(&slot.id)
                    && (0.0..WORLD_SIZE).contains(&x)
                    && (0.0..WORLD_SIZE).contains(&z)
                    && (-100.0..=1000.0).contains(&y)
                    && (found[0] - x).abs() <= 0.06
                    && (found[2] - z).abs() <= 0.06
                    && (found[1] + 0.05 - y).abs() <= 0.02,
                "Native roadway position differs from intended loot at {}",
                slot.id
            );
            ensure!(
                points
                    .insert(slot.id.clone(), (building.id.clone(), x, y, z))
                    .is_none(),
                "Repeated proposed loot point"
            );
        }
    }
    ensure!(!points.is_empty(), "No validated native loot anchors");
    Ok(points)
}

pub fn from_native_probe(
    placement: &Path,
    log: &Path,
    terrain: &Path,
    output: &Path,
) -> Result<()> {
    ensure!(
        terrain.extension().is_some_and(|ext| ext == "pbo"),
        "Pass the checked terrain PBO"
    );
    let terrain_sha = sha(terrain)?;
    let proposal = crate::read_json(placement)?;
    let points = checked_points(&proposal, log, &terrain_sha)?;
    write_native_points(&points, output)?;
    println!(
        "{} native floor loot anchors passed for {terrain_sha}",
        points.len()
    );
    Ok(())
}

pub(crate) fn write_native_points(points: &VerifiedPoints, output: &Path) -> Result<()> {
    ensure!(!points.is_empty(), "No validated native loot anchors");
    let file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(output)?;
    let mut table = csv::WriterBuilder::new().delimiter(b'\t').from_writer(file);
    table.write_record(["id", "building_id", "x", "y", "z", "item"])?;
    for (id, (building, x, y, z)) in points {
        table.serialize((id, building, x, y, z, "BandageDressing"))?;
    }
    table.flush()?;
    Ok(())
}

pub(crate) fn valid_key(key: &str) -> bool {
    !key.is_empty()
        && key.len() <= 64
        && key
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct CeReceipt {
    version: u8,
    terrain_sha256: String,
    files: BTreeMap<String, String>,
}

fn read_exclusions(path: &Path, terrain_sha: &str) -> Result<String> {
    if !path.is_dir() {
        return Ok(fs::read_to_string(path)?);
    }
    let receipt: CeReceipt = crate::read_json(&path.join("ce-plan.json"))?;
    ensure!(
        receipt.version == 1 && receipt.terrain_sha256 == terrain_sha,
        "Native CE selection belongs to a different terrain"
    );
    for name in [
        "mapgrouppos.xml",
        "mapgroupproto.xml",
        "ce-building-ids.txt",
    ] {
        ensure!(
            receipt.files.get(name) == Some(&sha(&path.join(name))?),
            "The native CE selection changed: {name}"
        );
    }
    Ok(fs::read_to_string(path.join("ce-building-ids.txt"))?)
}

pub fn export(placements: &Path, ce: &Path, terrain: &Path, output: &Path) -> Result<()> {
    ensure!(
        terrain.extension().is_some_and(|ext| ext == "pbo"),
        "Pass the packaged Berlin terrain PBO"
    );
    let terrain_sha256 = sha(terrain)?;
    let exclusions = read_exclusions(ce, &terrain_sha256)?;
    let mut ce = HashSet::new();
    for line in exclusions
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
    {
        ensure!(
            valid_key(line) && ce.insert(line),
            "Invalid or duplicate CE building ID: {line}"
        );
    }
    ensure!(
        ce.len() <= 12_000,
        "Native Central Economy exceeds the tested group profile"
    );
    let mut by_point = BTreeMap::new();
    let mut cells = BTreeMap::new();
    let mut bypassed = 0;
    let mut input = csv::ReaderBuilder::new()
        .delimiter(b'\t')
        .from_path(placements)?;
    for anchor in input.deserialize::<Anchor>() {
        let anchor = anchor?;
        ensure!(
            valid_key(&anchor.id)
                && valid_key(&anchor.building_id)
                && STOCK_LOOT.contains(&anchor.item.as_str())
                && (0.0..WORLD_SIZE).contains(&anchor.x)
                && (0.0..WORLD_SIZE).contains(&anchor.z)
                && (0.0..WORLD_SIZE).contains(&(anchor.x as f32 as f64))
                && (0.0..WORLD_SIZE).contains(&(anchor.z as f32 as f64))
                && (-100.0..=1000.0).contains(&anchor.y),
            "Invalid native loot point {}",
            anchor.id
        );
        if ce.contains(anchor.building_id.as_str()) {
            bypassed += 1;
            continue;
        }
        let cell = cell(&anchor);
        let count = cells
            .entry(cell)
            .and_modify(|count| *count += 1)
            .or_insert(1);
        ensure!(
            *count <= MAX_ANCHORS_PER_CELL,
            "Unexpected number of loot points in {cell:?}"
        );
        let key = anchor.id.clone();
        ensure!(
            by_point.insert(key.clone(), anchor).is_none(),
            "Repeated loot point {key}"
        );
        ensure!(
            by_point.len() <= MAX_ANCHORS,
            "Too many supplemental loot points"
        );
    }
    ensure!(
        !by_point.is_empty(),
        "No supplemental loot points passed the checks"
    );
    let catalog = Catalog {
        version: 1,
        terrain_sha256,
        anchors: by_point.into_values().collect(),
    };
    if output
        .extension()
        .is_some_and(|extension| extension == "sqlite3")
    {
        write_cell_catalog(output, &catalog)?;
    } else {
        write_json(output, &catalog)?;
        if fs::metadata(output)?.len() > MAX_MANIFEST_BYTES {
            fs::remove_file(output)?;
            anyhow::bail!("Loot catalog exceeds the relay size limit");
        }
    }
    println!(
        "{} supplemental loot points in {} cells; {bypassed} points left to Central Economy",
        catalog.anchors.len(),
        cells.len()
    );
    Ok(())
}
