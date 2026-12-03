use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions};
use std::io::{BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[path = "../facade_batch.rs"]
mod facade_batch;
use facade_batch::FacadeBatch;

const INPUT_FILES: [&str; 4] = [
    "coverage.json",
    "geometry.json",
    "identities.jsonl",
    "placements.json",
];
const EXPORT_FILES: [&str; 4] = [
    "cfgVehicles-city.hpp",
    "manifest.json",
    "template-names.csv",
    "terrain-builder-pilot.txt",
];
const RECEIPT: &str = "mlod-tile-state.json";

#[derive(Default)]
struct Progress {
    verified: usize,
    models: usize,
    problems: Vec<Value>,
}

impl Progress {
    fn write(&self, output: &Path, plan: &Value, next: Option<&str>) -> Result<()> {
        let complete = next.is_none() && self.problems.is_empty();
        let selection = plan.get("startTile").is_some() || plan.get("facadeStyle").is_some();
        let mut report = json!({"plan": plan, "verifiedTiles": self.verified, "verifiedModels": self.models,
            "nextTile": next, "failures": self.problems,
            "sourceBatchComplete": complete && !selection,
            "nativeValidationPending": true});
        if selection {
            report["selectedRangeComplete"] = json!(complete);
        }
        write_json(&output.join("mlod-source-report.json"), &report)
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Plan {
    format: String,
    version: u32,
    mode: String,
    terrain_wrp_sha256: String,
    tiles: Vec<PlannedTile>,
}

#[derive(Deserialize)]
struct PlannedTile {
    id: String,
    url: String,
    bounds: [i64; 4],
}

#[derive(Deserialize)]
struct SourceState {
    tile: SourceTile,
    sha256: BTreeMap<String, String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct SourceTile {
    tile: String,
    bounds: [i64; 4],
    source_url: String,
    source_sha256: String,
    geometry: String,
    placements: String,
    counts: BTreeMap<String, usize>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Geometry {
    crs: String,
    vertical_crs: String,
    axes: String,
    attribution: String,
    license: String,
    buildings: Vec<Building>,
}

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
struct Building {
    name: String,
    city_gml_id: String,
    class_name: String,
    native_model_path: String,
    #[serde(rename = "dayzXYZ")]
    dayz_xyz: [f64; 3],
    origin_utm: [f64; 3],
    tile: String,
    interior: Value,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Export {
    format: String,
    world: String,
    source_geometry_sha256: String,
    crs: String,
    vertical_crs: String,
    axes: String,
    attribution: String,
    license: String,
    buildings: Vec<Model>,
}

#[derive(Deserialize)]
struct Model {
    #[serde(flatten)]
    building: Building,
    file: String,
    sha256: String,
}

struct ExportInput {
    geometry: PathBuf,
    geometry_sha: String,
    facade_receipt: Option<(PathBuf, String)>,
}

fn is_sha(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

fn checked_file(path: &Path) -> Result<File> {
    ensure!(
        fs::symlink_metadata(path)?.is_file(),
        "Expected an ordinary file: {}",
        path.display()
    );
    File::open(path).with_context(|| path.display().to_string())
}

fn checked_dir(path: &Path) -> Result<()> {
    ensure!(
        fs::symlink_metadata(path)?.is_dir(),
        "Expected an ordinary directory: {}",
        path.display()
    );
    Ok(())
}

fn exists(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(_) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(error.into()),
    }
}

fn read_json<T: DeserializeOwned>(path: &Path) -> Result<T> {
    serde_json::from_reader(BufReader::new(checked_file(path)?))
        .with_context(|| path.display().to_string())
}

fn file_sha(path: &Path) -> Result<String> {
    let mut hasher = Sha256::new();
    std::io::copy(&mut checked_file(path)?, &mut hasher)?;
    Ok(format!("{:x}", hasher.finalize()))
}

fn write_json(path: &Path, value: &impl Serialize) -> Result<()> {
    let scratch = path.with_extension(format!("json.{}.tmp", std::process::id()));
    let result = (|| {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&scratch)?;
        serde_json::to_writer(&mut file, value)?;
        writeln!(file)?;
        file.sync_all()?;
        fs::rename(&scratch, path)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(scratch);
    }
    result
}

fn read_source(source: &Path, planned: &PlannedTile) -> Result<(SourceState, String, Geometry)> {
    checked_dir(source)?;
    let state_path = source.join("tile-state.json");
    let mut bytes = Vec::new();
    checked_file(&state_path)?.read_to_end(&mut bytes)?;
    let sha = format!("{:x}", Sha256::digest(&bytes));
    let state: SourceState = serde_json::from_slice(&bytes)?;
    let tile = &state.tile;
    ensure!(
        tile.tile == planned.id
            && tile.bounds == planned.bounds
            && tile.source_url == planned.url
            && is_sha(&tile.source_sha256)
            && tile.geometry == format!("{}/geometry.json", tile.tile)
            && tile.placements == format!("{}/placements.json", tile.tile),
        "Geometry checkpoint disagrees with the source plan"
    );
    ensure!(
        state.sha256.keys().map(String::as_str).eq(INPUT_FILES),
        "Unexpected source checkpoint files"
    );
    for (name, sha) in &state.sha256 {
        ensure!(
            file_sha(&source.join(name))? == *sha,
            "Changed source checkpoint file {name}"
        );
    }
    let geometry: Geometry = read_json(&source.join("geometry.json"))?;
    ensure!(
        geometry.crs == "EPSG:25833"
            && geometry.vertical_crs == "DHHN2016"
            && geometry.axes == "x_east_y_north_z_up_metres"
            && !geometry.attribution.is_empty()
            && !geometry.license.is_empty(),
        "Unexpected geometry coordinate system or source attribution"
    );
    ensure!(
        tile.counts.get("exportedBuildings") == Some(&geometry.buildings.len()),
        "Geometry model count disagrees with the source checkpoint"
    );
    Ok((state, sha, geometry))
}

fn list_files(path: &Path) -> Result<BTreeSet<String>> {
    checked_dir(path)?;
    fs::read_dir(path)?
        .map(|entry| {
            entry?
                .file_name()
                .into_string()
                .map_err(|name| anyhow::anyhow!("Unexpected filename: {name:?}"))
        })
        .collect()
}

fn verify_output(
    path: &Path,
    state: &SourceState,
    checkpoint_sha: &str,
    geometry: &Geometry,
    input: &ExportInput,
    existing: bool,
) -> Result<Value> {
    let count = geometry.buildings.len();
    let mut entries = BTreeSet::new();
    if existing {
        entries.insert(RECEIPT.to_owned());
    }
    let mut files = BTreeMap::new();
    if count > 0 {
        entries.extend(EXPORT_FILES.map(str::to_owned));
        entries.insert("models".into());
        ensure!(
            list_files(path)? == entries,
            "Unexpected export files at {}",
            path.display()
        );
        let export: Export = read_json(&path.join("manifest.json"))?;
        ensure!(
            export.format == "berlin-city-direct-mlod-1"
                && export.world == "berlinfull"
                && export.source_geometry_sha256 == input.geometry_sha
                && export.crs == geometry.crs
                && export.vertical_crs == geometry.vertical_crs
                && export.axes == geometry.axes
                && export.attribution == geometry.attribution
                && export.license == geometry.license
                && export.buildings.len() == count,
            "Exporter receipt disagrees with the verified input geometry"
        );
        let mut expected = BTreeSet::new();
        let tile = state.tile.tile.to_ascii_lowercase();
        for (model, building) in export.buildings.iter().zip(&geometry.buildings) {
            let name = &building.name;
            ensure!(
                *building == model.building
                    && building.tile == state.tile.tile
                    && name.starts_with("berlin_")
                    && name
                        .bytes()
                        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
                    && building.class_name == format!("Land_{name}")
                    && building.native_model_path
                        == format!(r"riffy\berlinfull\models\city\{tile}\{name}.p3d"),
                "Exported model identity or placement differs for {name}"
            );
            let filename = format!("{name}.p3d");
            ensure!(
                model.file == format!("models/{filename}") && expected.insert(filename),
                "Unexpected or repeated exported file for {name}"
            );
            let model_path = path.join(&model.file);
            let mut magic = [0; 4];
            checked_file(&model_path)?.read_exact(&mut magic)?;
            let sha = file_sha(&model_path)?;
            ensure!(
                &magic == b"MLOD" && sha == model.sha256,
                "Invalid or changed MLOD for {name}"
            );
            files.insert(model.file.clone(), sha);
        }
        ensure!(
            list_files(&path.join("models"))? == expected,
            "Unexpected files in MLOD models folder"
        );
        for name in EXPORT_FILES {
            files.insert(name.to_owned(), file_sha(&path.join(name))?);
        }
    } else {
        ensure!(
            list_files(path)? == entries,
            "Unexpected output for empty source tile"
        );
    }
    let mut receipt = json!({"format": "berlin-city-mlod-tile-1", "tile": state.tile.tile,
        "sourceCheckpointSha256": checkpoint_sha, "sourceArchiveSha256": state.tile.source_sha256,
        "inputFiles": state.sha256, "sourceIssues": state.tile.counts.get("sourceIssues"),
        "models": count, "files": files, "nativeValidationPending": true});
    if let Some((_, sha)) = &input.facade_receipt {
        receipt["facadeStyle"] =
            json!({"geometrySha256": input.geometry_sha, "styleReceiptSha256": sha});
    }
    Ok(receipt)
}

fn publish_tile(
    source: &Path,
    target: &Path,
    exporter: &Path,
    state: &SourceState,
    sha: &str,
    geometry: &Geometry,
    input: &ExportInput,
) -> Result<Value> {
    let parent = target.parent().context("Tile output needs a parent")?;
    let nonce = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
    let scratch = parent.join(format!(".mlod-tile-{}-{nonce}", std::process::id()));
    fs::create_dir(&scratch)?;
    let stage = scratch.join("output");
    let result = (|| {
        if geometry.buildings.is_empty() {
            fs::create_dir(&stage)?;
        } else {
            let output = Command::new(exporter)
                .arg("export")
                .arg(&input.geometry)
                .arg(&stage)
                .output()?;
            ensure!(
                output.status.success(),
                "Exporter exited {}: {}",
                output.status,
                String::from_utf8_lossy(&output.stderr).trim()
            );
        }
        let receipt = verify_output(&stage, state, sha, geometry, input, false)?;
        ensure!(
            file_sha(&source.join("tile-state.json"))? == sha,
            "Source checkpoint changed during export"
        );
        if let Some((receipt, receipt_sha)) = &input.facade_receipt {
            ensure!(
                file_sha(receipt)? == *receipt_sha
                    && file_sha(&input.geometry)? == input.geometry_sha,
                "Facade style input changed during export"
            );
        }
        write_json(&stage.join(RECEIPT), &receipt)?;
        ensure!(
            !exists(target)?,
            "Tile output appeared during export: {}",
            target.display()
        );
        fs::rename(stage, target)?;
        Ok(receipt)
    })();
    fs::remove_dir_all(scratch)?;
    if let Ok(receipt) = &result {
        ensure!(
            *receipt == read_json::<Value>(&target.join(RECEIPT))?,
            "Published tile receipt differs from the verified output"
        );
    }
    result
}

fn audit_failure(geometry: &Path, exporter: &Path) -> Result<Value> {
    let output = Command::new(exporter).arg("audit").arg(geometry).output()?;
    let audit = serde_json::from_slice::<Value>(&output.stdout).ok();
    Ok(json!({"exit": output.status.code(), "report": audit,
        "stderr": String::from_utf8_lossy(&output.stderr).trim()}))
}

fn wait_for_checkpoint(path: &Path, timeout: Duration) -> Result<bool> {
    let start = Instant::now();
    loop {
        if exists(path)? {
            return Ok(true);
        }
        let remaining = timeout.saturating_sub(start.elapsed());
        if remaining.is_zero() {
            return Ok(false);
        }
        std::thread::sleep(remaining.min(Duration::from_secs(2)));
    }
}

fn run(
    source: &Path,
    out: &Path,
    exporter: &Path,
    max_tiles: usize,
    follow: Option<Duration>,
    start_tile: Option<&str>,
    style_report: Option<&Path>,
) -> Result<bool> {
    checked_dir(source)?;
    let source = source.canonicalize()?;
    let plan_path = source.join("batch-plan.json");
    let mut plan: Plan = read_json(&plan_path)?;
    ensure!(
        plan.format == "berlin-city-building-batch"
            && plan.version == 1
            && plan.mode == "geometry"
            && !plan.tiles.is_empty()
            && is_sha(&plan.terrain_wrp_sha256),
        "Expected a terrain-pinned Berlin geometry batch"
    );
    let mut last = "";
    for tile in &plan.tiles {
        let name = tile.id.as_bytes();
        ensure!(
            name.len() == 13
                && name.starts_with(b"LoD2_")
                && name[8] == b'_'
                && name[5..8].iter().chain(&name[9..]).all(u8::is_ascii_digit)
                && tile.id.as_str() > last,
            "Invalid or unordered tile in source plan: {}",
            tile.id
        );
        last = &tile.id;
    }
    let facade = style_report
        .map(|report| FacadeBatch::read(report, &source, &plan))
        .transpose()?;
    if let Some(facade) = &facade {
        plan.tiles.retain(|tile| facade.contains(&tile.id));
    }
    let start = match start_tile {
        Some(start) => plan
            .tiles
            .iter()
            .position(|tile| tile.id == start)
            .context("The starting tile is missing from the source plan")?,
        None => 0,
    };
    let exporter_sha = file_sha(exporter)?;
    let exporter = exporter.canonicalize()?;
    let parent = out
        .parent()
        .filter(|path| !path.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
        .canonicalize()?;
    let out = parent.join(out.file_name().context("Output needs a directory name")?);
    ensure!(
        !out.starts_with(&source),
        "Output must be outside the geometry batch"
    );
    if !exists(&out)? {
        fs::create_dir(&out)?;
    }
    checked_dir(&out)?;
    let lock_path = out.join(".mlod-batch.lock");
    ensure!(
        !exists(&lock_path)? || fs::symlink_metadata(&lock_path)?.is_file(),
        "Invalid batch lock"
    );
    let lock = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .open(lock_path)?;
    lock.try_lock()
        .context("Another MLOD batch writer holds this output")?;
    let mut batch = json!({"format": "berlin-city-mlod-source-batch-1", "sourcePlanSha256": file_sha(&plan_path)?,
        "sourceTerrainWrpSha256": plan.terrain_wrp_sha256, "exporterSha256": exporter_sha,
        "expectedTiles": plan.tiles.len()});
    if start > 0 {
        batch["startTile"] = json!(plan.tiles[start].id);
        batch["skippedTiles"] = json!(start);
    }
    if let Some(facade) = &facade {
        batch["facadeStyle"] = facade.pin();
    }
    let pin = out.join("mlod-batch-plan.json");
    if exists(&pin)? {
        ensure!(
            read_json::<Value>(&pin)? == batch,
            "Existing MLOD batch uses different sources or exporter"
        );
    } else {
        ensure!(
            list_files(&out)? == BTreeSet::from([".mlod-batch.lock".into()]),
            "Use an empty MLOD batch directory"
        );
        write_json(&pin, &batch)?;
    }
    let failures = out.join("failures");
    if !exists(&failures)? {
        fs::create_dir(&failures)?;
    }
    checked_dir(&failures)?;

    let mut progress = Progress::default();
    let mut new_tiles = 0;
    let mut next = None;
    for (number, planned) in plan.tiles.iter().enumerate().skip(start) {
        let tile = source.join(&planned.id);
        let target = out.join(&planned.id);
        let existing = exists(&target)?;
        let source_exists = exists(&tile)?;
        if existing {
            ensure!(
                source_exists,
                "A previously exported source tile disappeared: {}",
                planned.id
            );
        } else {
            if new_tiles == max_tiles || (!source_exists && follow.is_none()) {
                next = Some(planned.id.as_str());
                break;
            }
            if let Some(timeout) = follow {
                let checkpoint = tile.join("tile-state.json");
                if !exists(&checkpoint)? {
                    progress.write(&out, &batch, Some(&planned.id))?;
                    println!("{}: waiting for the geometry checkpoint", planned.id);
                    if !wait_for_checkpoint(&checkpoint, timeout)? {
                        next = Some(planned.id.as_str());
                        break;
                    }
                }
            }
            new_tiles += 1;
        }
        let failure = failures.join(format!("{}.json", planned.id));
        let mut checkpoint_sha = None;
        let mut audit = None;
        let result = (|| {
            let (state, sha, geometry) = read_source(&tile, planned)?;
            checkpoint_sha = Some(sha);
            let sha = checkpoint_sha
                .as_deref()
                .context("Missing checkpoint hash")?;
            let input = match &facade {
                Some(facade) => {
                    facade.input(planned, &state, &geometry, &tile.join("geometry.json"))?
                }
                None => ExportInput {
                    geometry: tile.join("geometry.json"),
                    geometry_sha: state.sha256["geometry.json"].clone(),
                    facade_receipt: None,
                },
            };
            if exists(&failure)? {
                let earlier: Value = read_json(&failure)?;
                ensure!(
                    earlier["inputCheckpointSha256"]
                        .as_str()
                        .is_none_or(|old| old == sha),
                    "Previously failed input changed. Use a new MLOD batch for this version"
                );
            }
            if existing {
                let receipt = verify_output(&target, &state, sha, &geometry, &input, true)?;
                ensure!(
                    read_json::<Value>(&target.join(RECEIPT))? == receipt,
                    "Saved export receipt differs from the current input or files"
                );
            } else if let Err(error) =
                publish_tile(&tile, &target, &exporter, &state, sha, &geometry, &input)
            {
                if !geometry.buildings.is_empty() {
                    audit = Some(
                        audit_failure(&input.geometry, &exporter)
                            .unwrap_or_else(|error| json!({"error": error.to_string()})),
                    );
                }
                return Err(error);
            }
            Ok(geometry.buildings.len())
        })();
        match result {
            Ok(count) => {
                progress.verified += 1;
                progress.models += count;
                if exists(&failure)? {
                    fs::remove_file(&failure)?;
                }
                println!(
                    "{}: {} {count} MLOD models",
                    planned.id,
                    if existing { "verified" } else { "exported" }
                );
            }
            Err(error) => {
                let report = json!({"tile": planned.id, "inputCheckpointSha256": checkpoint_sha,
                    "error": format!("{error:#}"), "audit": audit});
                if exists(&failure)? {
                    let earlier: Value = read_json(&failure)?;
                    if earlier["inputCheckpointSha256"].is_null()
                        || earlier["inputCheckpointSha256"] == report["inputCheckpointSha256"]
                    {
                        write_json(&failure, &report)?;
                    }
                } else {
                    write_json(&failure, &report)?;
                }
                eprintln!("{}: {error:#}", planned.id);
                progress.problems.push(json!({"tile": planned.id, "error": report["error"],
                    "detail": format!("failures/{}.json", planned.id),
                    "invalidModels": report["audit"]["report"]["invalid"].as_array().map(Vec::len)}));
            }
        }
        if follow.is_some() && !existing {
            progress.write(
                &out,
                &batch,
                plan.tiles.get(number + 1).map(|tile| tile.id.as_str()),
            )?;
        }
    }
    progress.write(&out, &batch, next)?;
    Ok(progress.problems.is_empty())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let [source, out, exporter, options @ ..] = args.as_slice() else {
        bail!(
            "Usage: berlin-city-mlod-batch GEOMETRY_BATCH OUTPUT BERLIN_CITY_MLOD [--from-tile TILE] [--max-tiles N] [--follow-seconds N] [--facade-style-report REPORT.json]"
        );
    };
    let mut limit = None;
    let mut follow = None;
    let mut start_tile = None;
    let mut style_report = None;
    for option in options.chunks(2) {
        let [flag, value] = option else {
            bail!("Expected a value after {}", option[0].display());
        };
        if flag == Path::new("--facade-style-report") && style_report.is_none() {
            style_report = Some(value.as_path());
            continue;
        }
        let value = value.to_str().context("Expected a UTF-8 argument")?;
        match flag.to_str() {
            Some("--from-tile") if start_tile.is_none() => start_tile = Some(value),
            Some("--max-tiles") if limit.is_none() => limit = Some(value.parse::<usize>()?),
            Some("--follow-seconds") if follow.is_none() => {
                follow = Some(Duration::from_secs(value.parse()?))
            }
            _ => bail!("Unknown or repeated option {}", flag.display()),
        }
    }
    let max_tiles = limit.unwrap_or(if follow.is_some() { usize::MAX } else { 8 });
    ensure!(
        max_tiles > 0 && !follow.is_some_and(|timeout| timeout.is_zero()),
        "Expected a positive tile limit and wait time"
    );
    if !run(
        source,
        out,
        exporter,
        max_tiles,
        follow,
        start_tile,
        style_report,
    )? {
        bail!("Some tiles failed; see mlod-source-report.json and failures/");
    }
    Ok(())
}
