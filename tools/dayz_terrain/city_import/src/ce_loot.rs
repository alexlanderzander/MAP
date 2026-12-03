use crate::{fetch::sha, loot, read_json, world, write_json, WORLD_SIZE};
use anyhow::{anyhow, ensure, Context, Result};
use dayzmake_core::pbo::{TolerantRead, PBO};
use roxmltree::{Document, Node};
use serde::Deserialize;
use serde_json::json;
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
    model_pbos: Vec<ModelArchive>,
    probes: Vec<Probe>,
}

#[derive(Deserialize)]
struct ModelArchive {
    path: PathBuf,
    sha256: String,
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
    origin: [f64; 3],
    slots: Vec<[f64; 3]>,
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

fn surveyed_inputs(
    inputs: &Inputs,
    base: &Path,
    terrain_sha: &str,
) -> Result<BTreeMap<String, Surveyed>> {
    let mut surveys = BTreeMap::new();
    let mut building_ids = BTreeSet::new();
    for probe in &inputs.probes {
        let placements = base.join(&probe.placements);
        ensure!(
            fs::metadata(&placements)?.len() <= XML_LIMIT,
            "Too many placement proof records"
        );
        let proposal: loot::ProposedLoot = read_json(&placements)?;
        let log = base.join(&probe.script_log);
        ensure!(
            fs::metadata(&log)?.len() <= XML_LIMIT,
            "Native loot log exceeds the bounded input size"
        );
        loot::checked_points(&proposal, &log, terrain_sha)?;
        for b in proposal
            .buildings
            .into_iter()
            .filter(|b| !b.interior.slots.is_empty())
        {
            let key = canonical(&b.model);
            let name = format!("berlin_{}", b.id.to_ascii_lowercase());
            ensure!(
                loot::valid_key(&b.id)
                    && b.name == name
                    && loot::valid_key(&name)
                    && key.starts_with("riffy/berlinfull/models/city/")
                    && key.rsplit('/').next() == Some(format!("{name}.p3d").as_str())
                    && bounded_position(b.position.map(|f| f as f32))
                    && b.interior.slots.len() <= 128,
                "Invalid native building placement {}",
                b.id
            );
            ensure!(
                building_ids.insert(b.id.clone()),
                "Repeated surveyed building {}",
                b.id
            );
            let survey = Surveyed {
                id: b.id,
                class: format!("Land_{name}"),
                origin: b.position,
                slots: b.interior.slots.into_iter().map(|s| s.position).collect(),
            };
            ensure!(
                surveys.insert(key, survey).is_none(),
                "Repeated surveyed model"
            );
        }
    }
    ensure!(
        surveys.len() <= 600_000,
        "Too many surveyed building proofs"
    );
    Ok(surveys)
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
            let bounds = world::model_bounds(entry_data(model)?)?;
            ensure!(
                models.insert(key(model.name()), bounds.center).is_none(),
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
    for [px, py, pz] in &survey.slots {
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
            && input.model_pbos.len() <= MAX_PROBES,
        "Expected a bounded Berlin CE plan"
    );
    ensure!(
        !out.exists() && !out.is_symlink(),
        "Use a new CE plan output directory"
    );
    let base = plan.parent().context("CE plan input has no parent")?;
    let pbo = base.join(&input.terrain_pbo);
    let terrain_sha = sha(&pbo)?;
    let terrain = world::Terrain::read(&base.join(&input.source_wrp))?;
    let selection = package_entries(&pbo, |name| name.eq_ignore_ascii_case("berlinfull.wrp"))?;
    let [wrp] = selection.entries() else {
        anyhow::bail!("Expected a unique BerlinFull WRP in the packaged terrain");
    };
    let baked_count = world::check_baked_world(&terrain, entry_data(wrp)?, true)?;
    drop(selection);
    let mut surveys = surveyed_inputs(&input, base, &terrain_sha)?;
    let survey_candidates = surveys.len();
    let centers = model_centers(&input, base, &surveys)?;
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
    terrain.placements(|_, model, raw| {
        let model = canonical(model);
        let [x, y, z] = [
            world::float(raw, 36)?,
            world::float(raw, 40)?,
            world::float(raw, 44)?,
        ];
        let center = [x, y, z];
        if let Some(s) = surveys.remove(&model) {
            let expected: [f32; 3] =
                std::array::from_fn(|i| (s.origin[i] + centers[&model][i]) as f32);
            let unity = [1., 0., 0., 0., 1., 0., 0., 0., 1.];
            ensure!(
                center == expected
                    && bounded_position(center)
                    && unity
                        .iter()
                        .enumerate()
                        .all(|(i, v)| world::float(raw, i * 4).is_ok_and(|f| f == *v))
                    && !stock_classes.contains(&s.class.to_ascii_lowercase()),
                "Surveyed position differs from baked unrotated model {} or duplicates a prototype",
                s.id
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
        write_json(
            &scratch.join("ce-plan.json"),
            &json!({
                "version": 1, "terrainSha256": terrain_sha, "verifiedNativeObjectCount": baked_count,
                "inputSha256": sha(plan)?, "stockCandidates": stock_candidates,
                "stockGeometryMatches": matched_stock, "stockWithoutExactPlacement": stock_candidates - matched_stock,
                "surveyedCandidates": survey_candidates, "eligibleGroups": eligible,
                "groupLimit":input.group_limit, "selectedGroups": selected.len(),
                "selectedSurveyedGroups": surveyed, "selectedSurveyedSlots": slots,
                "modelPboSha256": input.model_pbos.iter().map(|p| &p.sha256).collect::<Vec<_>>(),
                "files": files,
            }),
        )?;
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
                origin: [x.into(), 30., z.into()],
                slots: vec![[x.into(), 30.1, z.into()]],
            }),
        }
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
