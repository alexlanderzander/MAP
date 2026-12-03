use crate::{fetch::sha, read_json, world, WORLD_SIZE};
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::fs::OpenOptions;
use std::path::Path;

const ROAD_PREFIX: &str = "dz/structures/roads/parts/";

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct RoadFit {
    world: String,
    source_route_id: String,
    source_node_start: usize,
    absolute_altitude: bool,
    tagged_structures_excluded: bool,
    model_count: usize,
    measurements: Vec<Part>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Part {
    model: String,
    model_sha256: String,
    origin_dayz: [f64; 3],
    yaw_pitch_roll_degrees: [f64; 3],
}

pub fn export(proof_path: &Path, stock_root: &Path, output: &Path) -> Result<()> {
    let fit: RoadFit = read_json(proof_path)?;
    ensure!(
        fit.world == "berlinfull"
            && fit.absolute_altitude
            && fit.tagged_structures_excluded
            && fit.model_count > 0
            && fit.measurements.len() == fit.model_count,
        "Expected an absolute BerlinFull dry stock-road fit with complete measurements"
    );
    ensure!(
        !fit.source_route_id.is_empty()
            && fit.source_route_id.len() <= 100
            && fit
                .source_route_id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c)),
        "Invalid Detailnetz road identifier"
    );
    let mut verified = BTreeMap::<String, String>::new();
    let rows = fit
        .measurements
        .into_iter()
        .enumerate()
        .map(|(index, part)| {
            let model = part.model.replace('\\', "/");
            ensure!(
                model
                    .strip_prefix(ROAD_PREFIX)
                    .is_some_and(|file| !file.contains('/')),
                "Expected an installed stock road P3D, got {model:?}"
            );
            let path = world::model_path(stock_root, &model)?;
            if !verified.contains_key(&model) {
                world::model_info(stock_root, &model)?;
                verified.insert(
                    model.clone(),
                    sha(&path).with_context(|| format!("Checking {model}"))?,
                );
            }
            ensure!(
                verified[&model] == part.model_sha256,
                "The fit used different model bytes for {model}"
            );
            let [x, y, z] = part.origin_dayz;
            let [yaw, pitch, roll] = part.yaw_pitch_roll_degrees;
            ensure!(
                (0.0..WORLD_SIZE).contains(&x)
                    && (0.0..WORLD_SIZE).contains(&z)
                    && (-1000.0..1000.0).contains(&y)
                    && yaw.is_finite()
                    && (-90.0..=90.0).contains(&pitch)
                    && (-180.0..=180.0).contains(&roll),
                "Invalid stock road pose at part {index}"
            );
            Ok(world::Placement {
                id: format!(
                    "road-{}-{}-{index}",
                    fit.source_route_id, fit.source_node_start
                ),
                model,
                x,
                y,
                z,
                yaw,
                scale: 1.0,
                height: None,
                pitch,
                roll,
            })
        })
        .collect::<Result<Vec<_>>>()?;
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(output)?;
    let mut table = csv::WriterBuilder::new().delimiter(b'\t').from_writer(file);
    for row in &rows {
        table.serialize(row)?;
    }
    table.flush()?;
    println!(
        "{} surveyed road placements from {} checked stock models",
        rows.len(),
        verified.len()
    );
    Ok(())
}
