use crate::{
    fetch::{feature_page, Manifest},
    file_in,
    world::{Placement, Terrain},
    ORIGIN, WORLD_SIZE,
};
use anyhow::{ensure, Context, Result};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs::OpenOptions;
use std::path::Path;

pub(super) const LEAFY: &str = "dz/plants/tree/t_betulapendula_2f.p3d";
pub(super) const NEEDLED: &str = "dz/plants/tree/t_pinussylvestris_2f.p3d";

fn height(value: &Value) -> Option<f64> {
    value
        .as_f64()
        .or_else(|| {
            value
                .as_str()
                .and_then(|value| value.replace(',', ".").parse().ok())
        })
        .filter(|value| (1.0..=45.0).contains(value))
}

fn tree(feature: &Value, terrain: &Terrain) -> Result<Option<Placement>> {
    let geometry = &feature["geometry"];
    if geometry.is_null() {
        return Ok(None);
    }
    ensure!(
        geometry["type"] == "Point",
        "Expected a tree with point geometry"
    );
    let e = geometry["coordinates"][0]
        .as_f64()
        .context("Tree lacks easting")?;
    let n = geometry["coordinates"][1]
        .as_f64()
        .context("Tree lacks northing")?;
    let (x, z) = (e - ORIGIN[0], n - ORIGIN[1]);
    if !(0.0..WORLD_SIZE).contains(&x) || !(0.0..WORLD_SIZE).contains(&z) {
        return Ok(None);
    }
    let id = feature["id"]
        .as_str()
        .context("Tree lacks the source ID")?
        .to_owned();
    let genus = feature["properties"]["gattung"]
        .as_str()
        .unwrap_or("")
        .to_ascii_lowercase();
    let needs_needles = matches!(
        genus.as_str(),
        "pinus" | "picea" | "abies" | "larix" | "pseudotsuga" | "taxus" | "thuja"
    );
    let model = if needs_needles { NEEDLED } else { LEAFY }.to_string();
    Ok(Some(Placement {
        id,
        model,
        x,
        y: terrain.ground(x, z)?,
        z,
        yaw: 0.0,
        scale: 1.0,
        height: height(&feature["properties"]["baumhoehe"]),
        pitch: 0.0,
        roll: 0.0,
    }))
}

pub(super) fn visit_surveyed(
    manifest: &Manifest,
    root: &Path,
    terrain: &Terrain,
    mut accept: impl FnMut(Option<Placement>) -> Result<()>,
) -> Result<()> {
    manifest.verify_selected(root, ["street_trees", "park_trees"])?;
    for kind in ["street_trees", "park_trees"] {
        let layer = manifest
            .sources
            .get(kind)
            .with_context(|| format!("Missing downloaded layer {kind}"))?;
        for item in &layer.artifacts {
            let page = feature_page(&file_in(root, &item.path)?)?;
            for record in page["features"].as_array().unwrap() {
                accept(tree(record, terrain)?)?;
            }
        }
    }
    Ok(())
}

pub fn export(sources: &Path, ground: &Path, output: &Path) -> Result<()> {
    let (manifest, root) = Manifest::load(sources)?;
    let terrain = Terrain::read(ground)?;
    let mut trees = BTreeMap::new();
    let mut duplicate_positions = 0;
    let mut missing_geometry = 0;
    visit_surveyed(&manifest, &root, &terrain, |tree| {
        if let Some(tree) = tree {
            // Same inventory point in the two overlapping inventories.
            // Prefer the street record, with no change to its source position.
            let position = (tree.x.to_bits(), tree.z.to_bits());
            match trees.entry(position) {
                std::collections::btree_map::Entry::Vacant(slot) => {
                    slot.insert(tree);
                }
                std::collections::btree_map::Entry::Occupied(_) => {
                    duplicate_positions += 1;
                }
            }
        } else {
            missing_geometry += 1;
        }
        Ok(())
    })?;
    ensure!(!trees.is_empty(), "No surveyed trees were exportable");
    let file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(output)?;
    let mut csv = csv::WriterBuilder::new().delimiter(b'\t').from_writer(file);
    for tree in trees.values() {
        csv.serialize(tree)?;
    }
    csv.flush()?;
    let measured_height = trees.values().filter(|tree| tree.height.is_some()).count();
    println!("{} surveyed tree positions; {measured_height} have measured heights; {duplicate_positions} duplicate positions; {missing_geometry} points without usable geometry", trees.len());
    Ok(())
}
