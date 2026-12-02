use crate::{fetch::sha, write_json, WORLD_SIZE};
use anyhow::{ensure, Result};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::Path;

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

fn valid_key(key: &str) -> bool {
    !key.is_empty()
        && key.len() <= 64
        && key
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
}

pub fn export(placements: &Path, ce: &Path, terrain: &Path, output: &Path) -> Result<()> {
    ensure!(
        terrain.extension().is_some_and(|ext| ext == "pbo"),
        "Pass the packaged Berlin terrain PBO"
    );
    let exclusions = fs::read_to_string(ce)?;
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
                && anchor.y.is_finite()
                && anchor.y.abs() < 1000.0,
            "Invalid native loot point {}",
            anchor.id
        );
        if ce.contains(anchor.building_id.as_str()) {
            bypassed += 1;
            continue;
        }
        let cell = ((anchor.x / 100.0) as u32, (anchor.z / 100.0) as u32);
        let count = cells
            .entry(cell)
            .and_modify(|count| *count += 1)
            .or_insert(1);
        ensure!(
            *count <= 2048,
            "Unexpected number of loot points in {cell:?}"
        );
        let key = anchor.id.clone();
        ensure!(
            by_point.insert(key.clone(), anchor).is_none(),
            "Repeated loot point {key}"
        );
    }
    ensure!(
        !by_point.is_empty(),
        "No supplemental loot points passed the checks"
    );
    let catalog = Catalog {
        version: 1,
        terrain_sha256: sha(terrain)?,
        anchors: by_point.into_values().collect(),
    };
    write_json(output, &catalog)?;
    println!(
        "{} supplemental loot points in {} cells; {bypassed} points left to Central Economy",
        catalog.anchors.len(),
        cells.len()
    );
    Ok(())
}
