use super::{
    ExportInput, Geometry, Plan, PlannedTile, SourceState, checked_file, file_sha, is_sha,
    read_json,
};
use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::path::{Path, PathBuf};

const DEFAULT_WALL: [f64; 4] = [0.66, 0.6, 0.5, 1.0];

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Report {
    format: String,
    source_manifest_sha256: String,
    tiles: Vec<Row>,
}

#[derive(Deserialize)]
struct Row {
    input: PathBuf,
    geometry: PathBuf,
    buildings: BTreeMap<String, usize>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Receipt {
    input_sha256: String,
    styled_sha256: String,
    source_key: String,
}

pub(super) struct FacadeBatch {
    report_sha: String,
    source_manifest_sha: String,
    tiles: BTreeMap<String, Row>,
}

fn basename(path: &Path) -> Option<&str> {
    path.file_name()?.to_str()
}

impl FacadeBatch {
    pub(super) fn read(report: &Path, source: &Path, plan: &Plan) -> Result<Self> {
        let mut bytes = Vec::new();
        checked_file(report)?.read_to_end(&mut bytes)?;
        let data: Report =
            serde_json::from_slice(&bytes).with_context(|| report.display().to_string())?;
        ensure!(
            data.format == "riffy-berlin-facade-style-1"
                && is_sha(&data.source_manifest_sha256)
                && !data.tiles.is_empty(),
            "Expected a nonempty Berlin facade style report"
        );
        let planned: BTreeSet<_> = plan.tiles.iter().map(|tile| tile.id.as_str()).collect();
        let mut tiles = BTreeMap::new();
        for row in data.tiles {
            let tile = row
                .input
                .parent()
                .and_then(basename)
                .context("Missing facade tile ID")?
                .to_owned();
            ensure!(
                planned.contains(tile.as_str()),
                "Facade tile {tile} is outside the geometry plan"
            );
            ensure!(
                basename(&row.input) == Some("geometry.json")
                    && basename(&row.geometry) == Some("geometry.json")
                    && row.input.canonicalize()? == source.join(&tile).join("geometry.json"),
                "Facade report does not name the original source for {tile}"
            );
            ensure!(
                tiles.insert(tile.clone(), row).is_none(),
                "Duplicate facade tile {tile}"
            );
        }
        Ok(Self {
            report_sha: format!("{:x}", Sha256::digest(&bytes)),
            source_manifest_sha: data.source_manifest_sha256,
            tiles,
        })
    }

    pub(super) fn contains(&self, tile: &str) -> bool {
        self.tiles.contains_key(tile)
    }

    pub(super) fn pin(&self) -> Value {
        json!({"reportSha256": self.report_sha, "sourceManifestSha256": self.source_manifest_sha})
    }

    pub(super) fn input(
        &self,
        planned: &PlannedTile,
        state: &SourceState,
        geometry: &Geometry,
        original: &Path,
    ) -> Result<ExportInput> {
        let row = &self.tiles[&planned.id];
        let cache_dir = row
            .geometry
            .parent()
            .context("Styled geometry has no cache directory")?;
        let receipt_path = cache_dir.join("receipt.json");
        let mut bytes = Vec::new();
        checked_file(&receipt_path)?.read_to_end(&mut bytes)?;
        let receipt: Receipt = serde_json::from_slice(&bytes)?;
        let key = format!(
            "{:x}",
            Sha256::digest(format!(
                "{}:{}",
                receipt.input_sha256, receipt.styled_sha256
            ))
        );
        ensure!(
            receipt.input_sha256 == state.sha256["geometry.json"]
                && receipt.styled_sha256 == file_sha(&row.geometry)?
                && receipt.source_key == key
                && basename(cache_dir) == Some(key.as_str())
                && cache_dir.parent().and_then(basename) == Some(planned.id.as_str()),
            "Facade cache has the wrong geometry or source identity for {}. Run style-buildings again.",
            planned.id
        );
        let reported = row
            .buildings
            .values()
            .try_fold(0usize, |total, count| total.checked_add(*count));
        ensure!(
            reported == Some(geometry.buildings.len()),
            "Facade report building count differs for {}",
            planned.id
        );
        check_visual_only(original, &row.geometry)?;
        Ok(ExportInput {
            geometry: row.geometry.canonicalize()?,
            geometry_sha: receipt.styled_sha256,
            facade_receipt: Some((receipt_path, format!("{:x}", Sha256::digest(&bytes)))),
        })
    }
}

fn buildings(document: &mut Value) -> Result<&mut Vec<Value>> {
    document["buildings"]
        .as_array_mut()
        .context("Expected facade geometry buildings")
}

fn surfaces(building: &mut Value) -> Result<&mut Vec<Value>> {
    building["visualSurfaces"]
        .as_array_mut()
        .context("Expected facade visual surfaces")
}

fn value_sha(value: &Value) -> Result<String> {
    let mut digest = Sha256::new();
    serde_json::to_writer(&mut digest, value)?;
    Ok(format!("{:x}", digest.finalize()))
}

fn original_wall_mask(original: &Path) -> Result<(String, Vec<Vec<usize>>)> {
    let mut document = read_json::<Value>(original)?;
    let mut mask = Vec::new();
    let baseline = json!(DEFAULT_WALL);
    for building in buildings(&mut document)? {
        ensure!(
            building.get("facadeStyle").is_none(),
            "Expected unstyled source geometry"
        );
        let mut eligible = Vec::new();
        for (index, surface) in surfaces(building)?.iter_mut().enumerate() {
            if surface["kind"] == "wall"
                && surface["color"].as_array().is_some_and(|channels| {
                    channels.len() == DEFAULT_WALL.len()
                        && channels
                            .iter()
                            .zip(DEFAULT_WALL)
                            .all(|(value, expected)| value.as_f64() == Some(expected))
                })
            {
                eligible.push(index);
                surface["color"] = baseline.clone();
            }
        }
        mask.push(eligible);
    }
    Ok((value_sha(&document)?, mask))
}

fn check_visual_only(original: &Path, styled: &Path) -> Result<()> {
    // Load only one complete geometry into memory at a time.
    let (baseline_sha, mask) = original_wall_mask(original)?;
    let mut document = read_json::<Value>(styled)?;
    let derived = buildings(&mut document)?;
    ensure!(
        derived.len() == mask.len(),
        "Styled geometry changed the building count"
    );
    let baseline = json!(DEFAULT_WALL);
    for (building, eligible) in derived.iter_mut().zip(mask) {
        let label = building
            .as_object_mut()
            .context("Expected styled building object")?
            .remove("facadeStyle");
        let mut changed = false;
        for index in eligible {
            let surface = surfaces(building)?
                .get_mut(index)
                .context("Styled geometry removed an exterior wall")?;
            let color = surface["color"]
                .as_array()
                .context("Expected styled RGBA channels")?;
            ensure!(
                surface["kind"] == "wall"
                    && color.len() == 4
                    && color.iter().all(|value| value
                        .as_f64()
                        .is_some_and(|channel| (0.0..=1.0).contains(&channel))),
                "Styled geometry changed a wall kind or supplied invalid RGBA"
            );
            changed |= color
                .iter()
                .zip(DEFAULT_WALL)
                .any(|(value, expected)| value.as_f64() != Some(expected));
            surface["color"] = baseline.clone();
        }
        ensure!(
            (changed
                && label
                    .as_ref()
                    .is_some_and(|value| value["basis"] == "reconstructed_from_block_attributes"))
                || (!changed && label.is_none()),
            "Facade reconstruction label disagrees with wall colors"
        );
    }
    ensure!(
        value_sha(&document)? == baseline_sha,
        "Styled input changed geometry or metadata outside generic wall colors"
    );
    Ok(())
}
