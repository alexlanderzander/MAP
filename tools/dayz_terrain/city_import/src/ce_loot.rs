pub(crate) mod batch;
pub(crate) mod batch_sources;

use crate::{fetch::sha, loot, read_json, world, write_json, WORLD_SIZE};
use anyhow::{anyhow, ensure, Context, Result};
use dayzmake_core::pbo::{TolerantRead, PBO};
use roxmltree::{Document, Node};
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    fs::{self, File},
    io::{BufReader, BufWriter, Write},
    path::{Path, PathBuf},
};

const MAX_GROUPS: usize = 12_000;
const MAX_PROBES: usize = 1_000;
const AREA: f64 = 500.0;
const NATIVE_LIMIT: u64 = 192 * 1024 * 1024;
const XML_LIMIT: u64 = 64 * 1024 * 1024;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Inputs {
    version: u8,
    group_limit: usize,
    terrain_pbo: PathBuf,
    source_wrp: PathBuf,
    stock_mission: PathBuf,
    model_pbos: Vec<PinnedFile>,
    #[serde(default)]
    model_indexes: Vec<PinnedFile>,
    #[serde(default)]
    probes: Vec<Probe>,
    #[serde(default)]
    probe_placements: Vec<PathBuf>,
    native_batch: Option<batch::ProofFiles>,
    #[serde(default)]
    native_batches: Vec<batch::ProofGroup>,
}

#[derive(Deserialize)]
struct PinnedFile {
    path: PathBuf,
    sha256: String,
}

#[derive(Deserialize)]
struct ModelIndex {
    format: String,
    tiles: Vec<ModelTile>,
}

#[derive(Deserialize)]
struct ModelTile {
    models: Vec<IndexedModel>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct IndexedModel {
    city_gml_id: String,
    class_name: String,
    path: String,
    odol_sha256: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Probe {
    placements: PathBuf,
    script_log: PathBuf,
}

struct Surveyed {
    id: String,
    class: String,
    model_sha256: Option<String>,
    origin: [f64; 3],
    slots: Vec<loot::ProposedSlot>,
}

struct Group {
    class: String,
    center: [f32; 3],
    stock_xml: Option<String>,
    surveyed: Option<Surveyed>,
}

fn canonical(path: &str) -> String {
    path.to_ascii_lowercase().replace('\\', "/")
}

fn xml_text(path: &Path) -> Result<String> {
    ensure!(
        fs::metadata(path)?.len() <= XML_LIMIT,
        "CE XML exceeds the bounded input size"
    );
    Ok(fs::read_to_string(path)?)
}

fn bounded_position(center: [f32; 3]) -> bool {
    center[0] >= 0.
        && f64::from(center[0]) < WORLD_SIZE
        && center[2] >= 0.
        && f64::from(center[2]) < WORLD_SIZE
        && (-100. ..=1000.).contains(&center[1])
}

fn position(text: &str) -> Result<[f32; 3]> {
    let fields = text
        .split_whitespace()
        .map(str::parse::<f32>)
        .collect::<Result<Vec<_>, _>>()?;
    let values: [f32; 3] = fields
        .try_into()
        .map_err(|_| anyhow!("Expected three CE coordinates"))?;
    ensure!(
        values.iter().all(|v| v.is_finite()),
        "Nonfinite CE coordinates"
    );
    Ok(values)
}

fn attr<'a, 'input>(node: Node<'a, 'input>, key: &str) -> Result<&'a str> {
    node.attribute(key)
        .with_context(|| format!("Missing CE {} {key}", node.tag_name().name()))
}

fn stock_groups(map: &str, proto: Node<'_, '_>) -> Result<BTreeMap<(String, [u32; 3]), Group>> {
    let mut defaults = BTreeMap::new();
    for row in proto
        .children()
        .filter(|n| n.has_tag_name("defaults"))
        .flat_map(|n| n.children().filter(|n| n.has_tag_name("default")))
        .filter(|n| n.attribute("lootmax").is_some())
    {
        defaults.insert(attr(row, "name")?, attr(row, "lootmax")?.parse::<usize>()?);
    }
    let usable = |node: Node<'_, '_>, fallback| -> Result<bool> {
        let name = node.tag_name().name();
        let n = node
            .attribute("lootmax")
            .map(str::parse::<usize>)
            .transpose()?;
        Ok(n.unwrap_or_else(|| defaults.get(name).copied().unwrap_or(fallback)) > 0)
    };
    let mut known = BTreeSet::new();
    for group in proto.children().filter(|n| n.has_tag_name("group")) {
        if !usable(group, 6)? {
            continue;
        }
        for container in group.children().filter(|n| n.has_tag_name("container")) {
            if usable(container, 4)? && container.children().any(|n| n.has_tag_name("point")) {
                known.insert(attr(group, "name")?.to_owned());
                break;
            }
        }
    }
    let doc = Document::parse(map)?;
    let root = doc.root_element();
    ensure!(
        root.has_tag_name("map"),
        "Expected the already flattened stock mission mapgrouppos.xml"
    );
    let mut groups = BTreeMap::new();
    for node in root.children().filter(|n| n.is_element()) {
        ensure!(
            node.has_tag_name("group"),
            "Use a bounded stock mission rather than unresolved CE includes"
        );
        let name = attr(node, "name")?;
        if !known.contains(name) || name.to_ascii_lowercase().starts_with("land_berlin_") {
            continue;
        }
        let center = position(attr(node, "pos")?)?;
        ensure!(bounded_position(center), "Out of bounds CE group {name}");
        let key = (name.to_ascii_lowercase(), center.map(f32::to_bits));
        let value = Group {
            class: name.to_owned(),
            center,
            stock_xml: Some(map[node.range()].to_owned()),
            surveyed: None,
        };
        ensure!(
            groups.insert(key, value).is_none(),
            "Repeated stock CE group at the same position"
        );
    }
    Ok(groups)
}

fn matching_yaw(xml: &str, matrix: &[u8]) -> Result<bool> {
    let doc = Document::parse(xml)?;
    let node = doc.root_element();
    let yaw = f64::from(world::float(matrix, 24)?)
        .atan2(f64::from(world::float(matrix, 32)?))
        .to_degrees();
    let close = |a: f64, b: f64| ((a - b + 180.).rem_euclid(360.) - 180.).abs() <= 0.01;
    if let Some(text) = node.attribute("rpy") {
        let [roll, pitch, source_yaw] = position(text)?.map(f64::from);
        let basis = |offset| -> Result<[f64; 3]> {
            Ok([
                world::float(matrix, offset)?.into(),
                world::float(matrix, offset + 4)?.into(),
                world::float(matrix, offset + 8)?.into(),
            ])
        };
        let [r, u, f] = [basis(0)?, basis(12)?, basis(24)?];
        let len = |v: [f64; 3]| v.iter().map(|x| x * x).sum::<f64>().sqrt();
        if !close(source_yaw, yaw)
            || !close(pitch, (f[1] / len(f)).clamp(-1., 1.).asin().to_degrees())
            || !close(roll, -(r[1] / len(r)).atan2(u[1] / len(u)).to_degrees())
        {
            return Ok(false);
        }
    }
    Ok(close(attr(node, "a")?.parse()?, 90. - yaw))
}

fn select(mut candidates: Vec<Group>, cap: usize) -> Vec<Group> {
    candidates.sort_by(|a, b| {
        // Prefer a proved surveyed house within a cell, and tie-break by native name and coordinates.
        b.surveyed
            .is_some()
            .cmp(&a.surveyed.is_some())
            .then(a.class.cmp(&b.class))
            .then(a.center.map(f32::to_bits).cmp(&b.center.map(f32::to_bits)))
    });
    let mut cells = BTreeMap::<[u32; 2], VecDeque<Group>>::new();
    for group in candidates {
        let key = [group.center[0], group.center[2]].map(|n| (f64::from(n) / AREA) as u32);
        cells.entry(key).or_default().push_back(group);
    }
    let mut queue: VecDeque<_> = cells.into_values().collect();
    if queue.len() > cap {
        let len = queue.len();
        queue = queue
            .into_iter()
            .enumerate()
            .filter_map(|(i, v)| (i * cap / len != (i + 1) * cap / len).then_some(v))
            .collect();
    }
    let mut out = Vec::new();
    while out.len() < cap {
        let Some(mut region) = queue.pop_front() else {
            break;
        };
        out.push(region.pop_front().unwrap());
        if !region.is_empty() {
            queue.push_back(region);
        }
    }
    out
}

fn package_entries(
    path: &Path,
    filter: impl Fn(&str) -> bool,
) -> Result<dayzmake_core::pbo::PboSelection> {
    PBO::read_entries_tolerant(
        &mut BufReader::new(File::open(path)?),
        filter,
        &TolerantRead::new(NATIVE_LIMIT),
    )
    .map_err(|e| anyhow!("{path:?}: {e}"))
}

fn entry_data(entry: &dayzmake_core::pbo::SelectedEntry) -> Result<&[u8]> {
    entry.data().map_err(|e| anyhow!("{}: {e}", entry.name()))
}

fn indexed_models(indexes: &[PinnedFile], base: &Path) -> Result<BTreeMap<String, IndexedModel>> {
    let mut models = BTreeMap::new();
    for index in indexes {
        let path = base.join(&index.path);
        ensure!(
            fs::metadata(&path)?.len() <= XML_LIMIT,
            "City model index exceeds the bounded input size"
        );
        let bytes = fs::read(&path)?;
        ensure!(
            format!("{:x}", Sha256::digest(&bytes)) == index.sha256,
            "City model index SHA-256 differs: {}",
            path.display()
        );
        let records: ModelIndex = serde_json::from_slice(&bytes)?;
        ensure!(
            records.format == "berlin-city-model-index-1" && !records.tiles.is_empty(),
            "Invalid city model index: {}",
            path.display()
        );
        for model in records.tiles.into_iter().flat_map(|tile| tile.models) {
            let key = canonical(&model.path);
            ensure!(
                model.path == key && models.insert(key, model).is_none(),
                "Repeated or noncanonical model path in city model indexes"
            );
        }
    }
    Ok(models)
}

fn recorded_model_sha(
    building: &loot::ProposedBuilding,
    key: &str,
    indexed: Option<&BTreeMap<String, IndexedModel>>,
) -> Result<Option<String>> {
    if let Some(indexed) = indexed {
        let row = indexed
            .get(key)
            .with_context(|| format!("No checked city model record for {}", building.id))?;
        ensure!(
            row.city_gml_id == building.id && row.class_name == format!("Land_{}", building.name),
            "Checked city model does not match the placement for {}",
            building.id
        );
        return Ok(Some(row.odol_sha256.clone()));
    }
    ensure!(
        building.name == format!("berlin_{}", building.id.to_ascii_lowercase()),
        "Disambiguated city model requires a checked city model index: {}",
        building.id
    );
    Ok(None)
}

fn read_placement(path: &Path) -> Result<loot::ProposedLoot> {
    ensure!(
        fs::metadata(path)?.len() <= XML_LIMIT,
        "Too many placement proof records"
    );
    let proposal: loot::ProposedLoot = read_json(path)?;
    ensure!(
        proposal.world == "berlinfull",
        "Expected BerlinFull loot candidates"
    );
    Ok(proposal)
}

fn validate_survey_placement(building: &loot::ProposedBuilding, point_limit: usize) -> Result<String> {
    let path = canonical(&building.model);
    ensure!(
        loot::valid_key(&building.id)
            && loot::valid_key(&building.name)
            && path.starts_with("riffy/berlinfull/models/city/")
            && path.rsplit('/').next() == Some(format!("{}.p3d", building.name).as_str())
            && bounded_position(building.position.map(|f| f as f32))
            && building.interior.slots.len() <= point_limit,
        "Invalid native building placement {}",
        building.id
    );
    Ok(path)
}

fn add_survey(
    building: loot::ProposedBuilding,
    indexed: Option<&BTreeMap<String, IndexedModel>>,
    surveys: &mut BTreeMap<String, Surveyed>,
    building_ids: &mut BTreeSet<String>,
    point_limit: usize,
) -> Result<()> {
    let path = validate_survey_placement(&building, point_limit)?;
    ensure!(
        building_ids.insert(building.id.clone()),
        "Repeated surveyed building {}",
        building.id
    );
    let model_sha256 = recorded_model_sha(&building, &path, indexed)?;
    let survey = Surveyed {
        id: building.id,
        class: format!("Land_{}", building.name),
        model_sha256,
        origin: building.position,
        slots: building.interior.slots,
    };
    ensure!(
        surveys.insert(path, survey).is_none(),
        "Repeated surveyed model"
    );
    Ok(())
}

fn surveyed_inputs(
    inputs: &Inputs,
    base: &Path,
    terrain_sha: &str,
) -> Result<BTreeMap<String, Surveyed>> {
    let mut surveys = BTreeMap::new();
    let mut building_ids = BTreeSet::new();
    let indexed = indexed_models(&inputs.model_indexes, base)?;
    let indexed = (!inputs.model_indexes.is_empty()).then_some(&indexed);
    for probe in &inputs.probes {
        let proposal = read_placement(&base.join(&probe.placements))?;
        let log = base.join(&probe.script_log);
        ensure!(
            fs::metadata(&log)?.len() <= XML_LIMIT,
            "Native loot log exceeds the bounded input size"
        );
        loot::checked_points(&proposal, &log, terrain_sha)?;
        for building in proposal
            .buildings
            .into_iter()
            .filter(|b| !b.interior.slots.is_empty())
        {
            add_survey(building, indexed, &mut surveys, &mut building_ids, 128)?;
        }
    }
    ensure!(
        surveys.len() <= 600_000,
        "Too many surveyed building proofs"
    );
    Ok(surveys)
}

struct NativeWorld {
    terrain: world::Terrain,
    terrain_sha: String,
    baked_sha: String,
    baked_count: usize,
}

fn native_world(input: &Inputs, base: &Path) -> Result<NativeWorld> {
    let pbo = base.join(&input.terrain_pbo);
    let terrain_sha = sha(&pbo)?;
    let terrain = world::Terrain::read(&base.join(&input.source_wrp))?;
    let selection = package_entries(&pbo, |name| name.eq_ignore_ascii_case("berlinfull.wrp"))?;
    let [wrp] = selection.entries() else {
        anyhow::bail!("Expected a unique BerlinFull WRP in the packaged terrain");
    };
    let bytes = entry_data(wrp)?;
    let baked_count = world::check_baked_world(&terrain, bytes, true)?;
    let baked_sha = format!("{:x}", Sha256::digest(bytes));
    Ok(NativeWorld {
        terrain,
        terrain_sha,
        baked_sha,
        baked_count,
    })
}

const IDENTITY: [f32; 9] = [1., 0., 0., 0., 1., 0., 0., 0., 1.];

fn survey_center(
    model: &str,
    survey: &Surveyed,
    local_center: [f64; 3],
    raw: &[u8],
) -> Result<[f32; 3]> {
    let center = [
        world::float(raw, 36)?,
        world::float(raw, 40)?,
        world::float(raw, 44)?,
    ];
    let expected = std::array::from_fn(|i| (survey.origin[i] + local_center[i]) as f32);
    ensure!(
        center == expected
            && bounded_position(center)
            && IDENTITY
                .iter()
                .enumerate()
                .all(|(i, v)| world::float(raw, i * 4).is_ok_and(|f| f == *v)),
        "Surveyed position differs from baked unrotated model {model}"
    );
    Ok(center)
}

fn model_centers(
    inputs: &Inputs,
    base: &Path,
    surveys: &BTreeMap<String, Surveyed>,
) -> Result<BTreeMap<String, [f64; 3]>> {
    let mut models = BTreeMap::new();
    for source in &inputs.model_pbos {
        let path = base.join(&source.path);
        ensure!(
            sha(&path)? == source.sha256,
            "Survey model archive SHA-256 differs: {}",
            path.display()
        );
        let (extensions, _) = PBO::read_headers(&mut BufReader::new(File::open(&path)?))
            .map_err(|e| anyhow!("{e}"))?;
        let prefix = extensions
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case("prefix"))
            .map(|(_, v)| canonical(v))
            .context("Missing native model PBO prefix")?;
        let key = |entry: &str| format!("{}/{}", prefix.trim_end_matches('/'), canonical(entry));
        let extracted = package_entries(&path, |entry| surveys.contains_key(&key(entry)))?;
        for model in extracted.entries() {
            let model_key = key(model.name());
            let bytes = entry_data(model)?;
            if let Some(expected) = &surveys[&model_key].model_sha256 {
                ensure!(
                    format!("{:x}", Sha256::digest(bytes)) == *expected,
                    "ODOL checksum differs from the checked city model index: {model_key}"
                );
            }
            let bounds = world::model_bounds(bytes)?;
            ensure!(
                models.insert(model_key, bounds.center).is_none(),
                "Duplicate native model across PBOs"
            );
        }
    }
    ensure!(
        models.len() == surveys.len(),
        "Some approved model paths are absent from the pinned PBOs"
    );
    Ok(models)
}

fn slots(group: &Group, writer: &mut impl Write) -> Result<usize> {
    let survey = group.surveyed.as_ref().unwrap();
    let [x, y, z] = group.center.map(f64::from);
    writeln!(writer, "    <group name=\"{}\" lootmax=\"2\"><usage name=\"Town\"/><container name=\"lootFloor\" lootmax=\"2\">", group.class)?;
    for category in ["food", "tools", "clothes"] {
        writeln!(writer, "        <category name=\"{category}\"/>")?;
    }
    writeln!(writer, "        <tag name=\"floor\"/>")?;
    for point in &survey.slots {
        let [px, py, pz] = point.position;
        // CE's unrotated prototype axes use +Z, +Y, -X relative to the baked object centre.
        writeln!(
            writer,
            "        <point pos=\"{:.6} {:.6} {:.6}\" range=\"0.250000\" height=\"0.250000\"/>",
            pz - z,
            py - y,
            x - px
        )?;
    }
    writeln!(writer, "    </container></group>")?;
    Ok(survey.slots.len())
}

fn write_outputs(
    out: &Path,
    selected: &[Group],
    prototypes: &str,
    close: usize,
) -> Result<(usize, usize)> {
    let mut map = BufWriter::new(File::create(out.join("mapgrouppos.xml"))?);
    let mut proto = BufWriter::new(File::create(out.join("mapgroupproto.xml"))?);
    let mut ids = BufWriter::new(File::create(out.join("ce-building-ids.txt"))?);
    writeln!(map, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<map>")?;
    proto.write_all(prototypes[..close].as_bytes())?;
    let mut survey_count = 0;
    let mut slot_count = 0;
    for group in selected {
        if let Some(source) = &group.stock_xml {
            writeln!(map, "    {source}")?;
        } else {
            let [x, y, z] = group.center;
            writeln!(
                map,
                "    <group name=\"{}\" pos=\"{x:.6} {y:.6} {z:.6}\" rpy=\"0 0 0\" a=\"90\"/>",
                group.class
            )?;
            writeln!(ids, "{}", group.surveyed.as_ref().unwrap().id)?;
            survey_count += 1;
            slot_count += slots(group, &mut proto)?;
        }
    }
    writeln!(map, "</map>")?;
    proto.write_all(prototypes[close..].as_bytes())?;
    map.flush()?;
    proto.flush()?;
    ids.flush()?;
    Ok((survey_count, slot_count))
}

pub fn export(plan: &Path, out: &Path) -> Result<()> {
    let input: Inputs = read_json(plan)?;
    ensure!(
        input.version == 1
            && (1..=MAX_GROUPS).contains(&input.group_limit)
            && input.probes.len() <= MAX_PROBES
            && input.model_pbos.len() <= MAX_PROBES
            && input.model_indexes.len() <= MAX_PROBES,
        "Expected a bounded Berlin CE plan"
    );
    ensure!(
        !out.exists() && !out.is_symlink(),
        "Use a new CE plan output directory"
    );
    let base = plan.parent().context("CE plan input has no parent")?;
    let native = native_world(&input, base)?;
    let proof_groups = batch::proof_groups(&input)?;
    let (mut surveys, centers, batch_receipts) = if proof_groups.is_empty() {
        let surveys = surveyed_inputs(&input, base, &native.terrain_sha)?;
        let centers = model_centers(&input, base, &surveys)?;
        (surveys, centers, Vec::new())
    } else {
        let verified = batch::accepted_surveys(&input, base, &native, &proof_groups)?;
        (verified.surveys, verified.centers, verified.receipts)
    };
    let survey_candidates = surveys.len();
    let mission = base.join(&input.stock_mission);
    let prototypes = xml_text(&mission.join("mapgroupproto.xml"))?;
    let doc = Document::parse(&prototypes)?;
    let root = doc.root_element();
    ensure!(
        root.has_tag_name("prototype"),
        "Unexpected native CE prototype root"
    );
    let stock_classes: BTreeSet<_> = root
        .children()
        .filter(|n| n.has_tag_name("group"))
        .filter_map(|n| n.attribute("name"))
        .map(str::to_ascii_lowercase)
        .collect();
    let close = prototypes[..root.range().end]
        .rfind("</prototype")
        .context("Missing CE prototype closing tag")?;
    let mut stock = stock_groups(&xml_text(&mission.join("mapgrouppos.xml"))?, root)?;
    let stock_candidates = stock.len();
    let mut groups = Vec::new();
    let mut survey_placed = BTreeSet::new();
    native.terrain.placements(|_, model, raw| {
        let model = canonical(model);
        let [x, y, z] = [
            world::float(raw, 36)?,
            world::float(raw, 40)?,
            world::float(raw, 44)?,
        ];
        let center = [x, y, z];
        if let Some(s) = surveys.remove(&model) {
            survey_center(&model, &s, centers[&model], raw)?;
            ensure!(
                !stock_classes.contains(&s.class.to_ascii_lowercase()),
                "Surveyed class duplicates a stock prototype: {}",
                s.class
            );
            survey_placed.insert(model);
            groups.push(Group {
                class: s.class.clone(),
                center,
                stock_xml: None,
                surveyed: Some(s),
            });
        } else if survey_placed.contains(&model) {
            anyhow::bail!("Repeated surveyed building instance {model}");
        } else if let Some(stem) = model
            .rsplit('/')
            .next()
            .and_then(|n| n.strip_suffix(".p3d"))
        {
            let key = (format!("land_{stem}"), center.map(f32::to_bits));
            if let Some(g) = stock.remove(&key) {
                if matching_yaw(g.stock_xml.as_ref().unwrap(), raw)? {
                    groups.push(g);
                }
            }
        }
        Ok(())
    })?;
    ensure!(
        surveys.is_empty(),
        "Some surveyed loot objects are absent from the baked WRP"
    );
    let matched_stock = groups.len() - survey_candidates;
    let eligible = groups.len();
    let selected = select(groups, input.group_limit);
    ensure!(
        !selected.is_empty(),
        "No eligible central economy groups in this world"
    );
    let scratch = out.with_extension(format!("part.{}", std::process::id()));
    fs::create_dir(&scratch)?;
    let result = (|| {
        let (surveyed, slots) = write_outputs(&scratch, &selected, &prototypes, close)?;
        let files = [
            "mapgrouppos.xml",
            "mapgroupproto.xml",
            "ce-building-ids.txt",
        ]
        .into_iter()
        .map(|name| Ok((name, sha(&scratch.join(name))?)))
        .collect::<Result<BTreeMap<_, _>>>()?;
        let mut receipt = json!({
            "version": 1, "terrainSha256": native.terrain_sha, "verifiedNativeObjectCount": native.baked_count,
            "inputSha256": sha(plan)?, "stockCandidates": stock_candidates,
            "stockGeometryMatches": matched_stock, "stockWithoutExactPlacement": stock_candidates - matched_stock,
            "surveyedCandidates": survey_candidates, "eligibleGroups": eligible,
            "groupLimit":input.group_limit, "selectedGroups": selected.len(),
            "selectedSurveyedGroups": surveyed, "selectedSurveyedSlots": slots,
            "modelPboSha256": input.model_pbos.iter().map(|p| &p.sha256).collect::<Vec<_>>(),
            "files": files,
        });
        if !input.model_indexes.is_empty() {
            receipt["modelIndexSha256"] = json!(input
                .model_indexes
                .iter()
                .map(|p| &p.sha256)
                .collect::<Vec<_>>());
        }
        if input.native_batch.is_some() {
            receipt["nativeBatch"] = batch_receipts
                .first()
                .context("Missing batch receipt")?
                .clone();
        } else if !batch_receipts.is_empty() {
            receipt["nativeBatches"] = json!(batch_receipts);
        }
        write_json(&scratch.join("ce-plan.json"), &receipt)?;
        ensure!(
            !out.exists() && !out.is_symlink(),
            "Target directory appeared during export"
        );
        fs::rename(&scratch, out)?;
        println!("{} of {eligible} eligible native CE groups, including {surveyed} surveyed buildings with {slots} proven floor slots", selected.len());
        Ok(())
    })();
    if result.is_err() {
        fs::remove_dir_all(scratch)?;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn group(class: &str, x: f32, z: f32, surveyed: bool) -> Group {
        Group {
            class: class.into(),
            center: [x, 30., z],
            stock_xml: None,
            surveyed: surveyed.then(|| Surveyed {
                id: class.into(),
                class: class.into(),
                model_sha256: None,
                origin: [x.into(), 30., z.into()],
                slots: vec![loot::ProposedSlot {
                    id: class.into(),
                    position: [x.into(), 30.1, z.into()],
                }],
            }),
        }
    }

    #[test]
    fn disambiguated_city_names_require_the_exact_index_record() {
        for (id, tile, stem) in [
            (
                "DEBE00YYWk0000Bb",
                "lod2_389_5818",
                "berlin_debe00yywk0000bb_b17a94967fc50946",
            ),
            (
                "DEBE06YYD00003kS",
                "lod2_372_5806",
                "berlin_debe06yyd00003ks_e12dda3d8fa30d9b",
            ),
            (
                "DEBE06YYD00007bc",
                "lod2_372_5808",
                "berlin_debe06yyd00007bc_2e31328e0ef38b55",
            ),
        ] {
            let path = format!("riffy/berlinfull/models/city/{tile}/{stem}.p3d");
            let mut building = loot::ProposedBuilding {
                id: id.into(),
                name: stem.into(),
                model: path.clone(),
                position: [1., 30., 2.],
                interior: loot::ProposedInterior { slots: Vec::new() },
            };
            let mut index = BTreeMap::from([(
                path.clone(),
                IndexedModel {
                    city_gml_id: id.into(),
                    class_name: format!("Land_{stem}"),
                    path: path.clone(),
                    odol_sha256: "a".repeat(64),
                },
            )]);
            assert!(recorded_model_sha(&building, &path, None).is_err());
            assert_eq!(
                recorded_model_sha(&building, &path, Some(&index)).unwrap(),
                Some("a".repeat(64))
            );
            assert!(recorded_model_sha(
                &building,
                "riffy/berlinfull/models/city/wrong.p3d",
                Some(&index)
            )
            .is_err());

            index.get_mut(&path).unwrap().city_gml_id = id.to_ascii_uppercase();
            assert!(recorded_model_sha(&building, &path, Some(&index)).is_err());
            index.get_mut(&path).unwrap().city_gml_id = id.into();
            index
                .get_mut(&path)
                .unwrap()
                .class_name
                .push_str("_changed");
            assert!(recorded_model_sha(&building, &path, Some(&index)).is_err());

            building.name = format!("berlin_{}", id.to_ascii_lowercase());
            assert_eq!(recorded_model_sha(&building, &path, None).unwrap(), None);
        }
    }

    #[test]
    #[ignore = "requires the signed city shards and their placement records"]
    fn signed_disambiguated_models_match_their_approved_index() -> Result<()> {
        let plan = PathBuf::from(std::env::var("RIFFY_CE_FIXTURE_INPUT")?);
        let base = plan.parent().context("Fixture plan has no parent")?;
        let inputs: Inputs = read_json(&plan)?;
        let indexed = indexed_models(&inputs.model_indexes, base)?;
        let mut surveys = BTreeMap::new();
        for proof in &inputs.probes {
            let proposed: loot::ProposedLoot = read_json(&base.join(&proof.placements))?;
            for building in proposed.buildings {
                if building.interior.slots.is_empty()
                    || building.name == format!("berlin_{}", building.id.to_ascii_lowercase())
                {
                    continue;
                }
                let key = canonical(&building.model);
                let model_sha256 = recorded_model_sha(&building, &key, Some(&indexed))?;
                surveys.insert(
                    key,
                    Surveyed {
                        id: building.id,
                        class: format!("Land_{}", building.name),
                        model_sha256,
                        origin: building.position,
                        slots: building.interior.slots,
                    },
                );
            }
        }
        assert_eq!(surveys.len(), 3);
        assert_eq!(model_centers(&inputs, base, &surveys)?.len(), 3);

        let altered = surveys.values_mut().next().unwrap();
        altered.model_sha256 = Some("0".repeat(64));
        let error = model_centers(&inputs, base, &surveys).unwrap_err();
        assert!(error.to_string().contains("ODOL checksum differs"));
        Ok(())
    }

    #[test]
    fn cap_accounts_for_stock_and_surveyed_houses_before_filling_dense_cells() {
        let selected = select(
            vec![
                group("StockDenseB", 300., 200., false),
                group("StockFarNorth", 300., 2000., false),
                group("StockFarEast", 2300., 200., false),
                group("Surveyed", 320., 210., true),
                group("StockDenseA", 320., 205., false),
            ],
            3,
        );
        assert_eq!(
            selected
                .iter()
                .map(|g| g.class.as_str())
                .collect::<Vec<_>>(),
            ["Surveyed", "StockFarNorth", "StockFarEast"]
        );
    }
}
