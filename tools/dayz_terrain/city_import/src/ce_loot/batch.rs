use super::*;
use serde::Serialize;

pub(super) const MAX_BUILDINGS: usize = 1_024;
pub(super) const MAX_POINTS: usize = 12_288;
const FORMAT: &str = "berlin-native-loot-batch-1";

#[derive(Deserialize)]
pub(super) struct ProofFiles {
    pub(super) plan: PathBuf,
    pub(super) results: PathBuf,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct ProofGroup {
    probe_placements: Vec<PathBuf>,
    #[serde(flatten)]
    proof: ProofFiles,
}

type PendingProof<'a> = (&'a [PathBuf], &'a ProofFiles);

pub(super) fn proof_groups(input: &Inputs) -> Result<Vec<PendingProof<'_>>> {
    ensure!(
        input.native_batch.is_some() == !input.probe_placements.is_empty()
            && input.native_batches.len() <= MAX_PROBES
            && (input.native_batch.is_none() || input.native_batches.is_empty())
            && (input.probes.is_empty()
                || (input.native_batch.is_none() && input.native_batches.is_empty())),
        "Use either legacy native probe files, one nativeBatch, or an array of nativeBatches"
    );
    if let Some(proof) = &input.native_batch {
        return Ok(vec![(input.probe_placements.as_slice(), proof)]);
    }
    Ok(input
        .native_batches
        .iter()
        .map(|group| (group.probe_placements.as_slice(), &group.proof))
        .collect())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct BatchPlan {
    format: &'static str,
    terrain_sha256: String,
    source_wrp_sha256: String,
    baked_wrp_sha256: String,
    model_pbos: BTreeMap<String, String>,
    model_index_sha256: Vec<String>,
    buildings: Vec<Building>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Building {
    id: String,
    class_name: String,
    model: String,
    wrp_id: u32,
    origin: [f64; 3],
    center: [f32; 3],
    points: Vec<loot::ProposedSlot>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Results {
    format: String,
    plan_sha256: String,
    terrain_sha256: String,
    buildings: Vec<BuildingResult>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct BuildingResult {
    id: String,
    matches: u32,
    class_name: String,
    origin: [f64; 3],
    basis: [f64; 9],
    points: Vec<FloorObservation>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EmptyPointResult {}

#[derive(Deserialize)]
#[serde(untagged)]
enum FloorObservation {
    Sample(PointResult),
    Empty(EmptyPointResult),
    Null(()),
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Measured {
    Boolean(bool),
    Number(u8),
}

fn native_measured<'de, D: serde::Deserializer<'de>>(input: D) -> Result<bool, D::Error> {
    match Measured::deserialize(input)? {
        Measured::Boolean(value) => Ok(value),
        Measured::Number(0) => Ok(false),
        Measured::Number(1) => Ok(true),
        Measured::Number(_) => Err(serde::de::Error::custom(
            "native measurement status must be 0 or 1",
        )),
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct PointResult {
    id: String,
    #[serde(rename = "dayzXYZ")]
    position: [f64; 3],
    #[serde(deserialize_with = "native_measured")]
    measured: bool,
    roadway: f64,
    terrain: f64,
}

struct Requests {
    plans: Vec<BatchPlan>,
    surveys: BTreeMap<String, Surveyed>,
    centers: BTreeMap<String, [f64; 3]>,
}

fn requests(
    input: &Inputs,
    base: &Path,
    native: &NativeWorld,
    placement_groups: &[&[PathBuf]],
) -> Result<Requests> {
    ensure!(
        input.version == 1
            && input.probes.is_empty()
            && (1..=MAX_PROBES).contains(&placement_groups.len())
            && placement_groups
                .iter()
                .all(|paths| (1..=MAX_PROBES).contains(&paths.len()))
            && (1..=MAX_PROBES).contains(&input.model_indexes.len())
            && (1..=MAX_PROBES).contains(&input.model_pbos.len()),
        "Native loot batches need source placements and pinned city indexes and PBOs"
    );
    let mut surveys = BTreeMap::new();
    let mut group_by_model = BTreeMap::new();
    {
        let indexed = indexed_models(&input.model_indexes, base)?;
        let mut building_ids = BTreeSet::new();
        let mut slot_ids = BTreeSet::new();
        for (group_index, paths) in placement_groups.iter().enumerate() {
            let first_building = surveys.len();
            let first_slot = slot_ids.len();
            for path in *paths {
                for building in read_placement(&base.join(path))?.buildings {
                    if building.interior.slots.is_empty() {
                        continue;
                    }
                    for point in &building.interior.slots {
                        ensure!(
                            loot::valid_key(&point.id)
                                && bounded_position(point.position.map(|f| f as f32))
                                && slot_ids.insert(point.id.clone()),
                            "Invalid or repeated requested slot {}",
                            point.id
                        );
                    }
                    let model = canonical(&building.model);
                    add_survey(
                        building,
                        Some(&indexed),
                        &mut surveys,
                        &mut building_ids,
                        MAX_POINTS,
                    )?;
                    group_by_model.insert(model, group_index);
                    ensure!(
                        surveys.len() - first_building <= MAX_BUILDINGS
                            && slot_ids.len() - first_slot <= MAX_POINTS,
                        "Native loot batch exceeds {MAX_BUILDINGS} buildings or {MAX_POINTS} points"
                    );
                }
            }
            ensure!(surveys.len() > first_building, "Native loot batch is empty");
        }
    }

    let mut model_pbos = BTreeMap::new();
    for archive in &input.model_pbos {
        let name = archive
            .path
            .file_name()
            .and_then(|s| s.to_str())
            .context("Invalid city package basename")?;
        ensure!(
            name.strip_suffix(".pbo").is_some_and(loot::valid_key)
                && name != "berlinfull.pbo"
                && model_pbos
                    .insert(name.into(), archive.sha256.clone())
                    .is_none(),
            "Invalid or repeated city package {name}"
        );
    }
    let centers = model_centers(input, base, &surveys)?;
    let mut buildings: Vec<BTreeMap<String, Building>> = (0..placement_groups.len())
        .map(|_| BTreeMap::new())
        .collect();
    native.terrain.placements(|wrp_id, model, raw| {
        let path = canonical(model);
        if let Some(survey) = surveys.get(&path) {
            let center = survey_center(&path, survey, centers[&path], raw)?;
            let building = Building {
                id: survey.id.clone(),
                class_name: survey.class.clone(),
                model: path.clone(),
                wrp_id,
                origin: survey.origin,
                center,
                points: survey.slots.clone(),
            };
            ensure!(
                buildings[group_by_model[&path]]
                    .insert(path, building)
                    .is_none(),
                "Repeated surveyed placement {model}"
            );
        }
        Ok(())
    })?;
    ensure!(
        buildings.iter().map(BTreeMap::len).sum::<usize>() == surveys.len(),
        "Some requested buildings are missing from the checked WRP"
    );
    let source_sha = native.terrain.sha256();
    let index_sha: Vec<_> = input
        .model_indexes
        .iter()
        .map(|p| p.sha256.clone())
        .collect();
    let plans = buildings
        .into_iter()
        .map(|buildings| BatchPlan {
            format: FORMAT,
            terrain_sha256: native.terrain_sha.clone(),
            source_wrp_sha256: source_sha.clone(),
            baked_wrp_sha256: native.baked_sha.clone(),
            model_pbos: model_pbos.clone(),
            model_index_sha256: index_sha.clone(),
            buildings: buildings.into_values().collect(),
        })
        .collect();
    Ok(Requests {
        plans,
        surveys,
        centers,
    })
}

fn reconcile(plan: &BatchPlan, plan_sha: &str, results: Results) -> Result<loot::VerifiedPoints> {
    ensure!(
        results.format == FORMAT
            && results.terrain_sha256 == plan.terrain_sha256
            && results.plan_sha256 == plan_sha
            && results.buildings.len() == plan.buildings.len(),
        "Native loot results are incomplete or belong to a different checked batch or terrain"
    );
    let mut rows = BTreeMap::new();
    for row in results.buildings {
        ensure!(
            rows.insert(row.id.clone(), row).is_none(),
            "Repeated native building result"
        );
    }
    let close = |a: f64, b: f64, tolerance: f64| (a - b).abs() <= tolerance;
    let mut passed = BTreeMap::new();
    for building in &plan.buildings {
        let row = rows
            .remove(&building.id)
            .with_context(|| format!("Missing native result for {}", building.id))?;
        let verified_building = row.matches == 1
            && row.class_name == building.class_name
            && row
                .origin
                .into_iter()
                .zip(building.origin)
                .all(|(a, b)| close(a, b, 0.06))
            && row
                .basis
                .into_iter()
                .zip(IDENTITY)
                .all(|(a, b)| close(a, f64::from(b), 0.02));
        ensure!(
            row.points.len() == building.points.len(),
            "Incomplete slot results for {}",
            building.id
        );
        let mut points = BTreeMap::new();
        // A failed native floor sample can occupy a slot with an empty result.
        for observation in row.points {
            let FloorObservation::Sample(point) = observation else {
                continue;
            };
            ensure!(
                points.insert(point.id.clone(), point).is_none(),
                "Repeated native slot result"
            );
        }
        for point in &building.points {
            let Some(evidence) = points.remove(&point.id) else {
                continue;
            };
            ensure!(
                evidence
                    .position
                    .into_iter()
                    .zip(point.position)
                    .all(|(a, b)| close(a, b, 0.06)),
                "Native probe measured a different position for {}",
                point.id
            );
            let [x, y, z] = point.position;
            if verified_building
                && evidence.measured
                && close(evidence.roadway, y - 0.05, 0.02)
                && (evidence.roadway - evidence.terrain).abs() > 0.03
            {
                passed.insert(point.id.clone(), (building.id.clone(), x, y, z));
            }
        }
        ensure!(
            points.is_empty(),
            "Unexpected native slot result for {}",
            building.id
        );
    }
    Ok(passed)
}

pub(super) struct AcceptedBatches {
    pub(super) surveys: BTreeMap<String, Surveyed>,
    pub(super) centers: BTreeMap<String, [f64; 3]>,
    pub(super) receipts: Vec<serde_json::Value>,
}

fn checked_results(
    plan: &BatchPlan,
    proof: &ProofFiles,
    base: &Path,
) -> Result<(loot::VerifiedPoints, serde_json::Value)> {
    let mut manifest = serde_json::to_vec(plan)?;
    manifest.push(b'\n');
    let plan_path = base.join(&proof.plan);
    let result_path = base.join(&proof.results);
    ensure!(
        fs::metadata(&plan_path)?.len() == manifest.len() as u64
            && fs::read(&plan_path)? == manifest,
        "Native loot probe plan differs from the checked world, packages or placements"
    );
    ensure!(
        fs::metadata(&result_path)?.len() <= XML_LIMIT,
        "Native batch results exceed the bounded input size"
    );
    let plan_sha256 = format!("{:x}", Sha256::digest(&manifest));
    let results = fs::read(&result_path)?;
    let decoded: Results = serde_json::from_slice(&results)?;
    let unreported_slots = decoded
        .buildings
        .iter()
        .flat_map(|building| &building.points)
        .filter(|point| !matches!(point, FloorObservation::Sample(_)))
        .count();
    let passed = reconcile(plan, &plan_sha256, decoded)?;
    let receipt = json!({
        "planSha256": plan_sha256,
        "resultsSha256": format!("{:x}", Sha256::digest(&results)),
        "unreportedSlotResultCount": unreported_slots,
    });
    Ok((passed, receipt))
}

pub(super) fn accepted_surveys(
    input: &Inputs,
    base: &Path,
    native: &NativeWorld,
    groups: &[PendingProof<'_>],
) -> Result<AcceptedBatches> {
    let placements: Vec<_> = groups.iter().map(|(paths, _)| *paths).collect();
    let Requests {
        plans,
        surveys: mut requested,
        mut centers,
    } = requests(input, base, native, &placements)?;
    let mut surveys = BTreeMap::new();
    let mut receipts = Vec::with_capacity(groups.len());
    let mut passed_count = 0;
    for (plan, (_, proof)) in plans.into_iter().zip(groups) {
        let (passed, receipt) = checked_results(&plan, proof, base)?;
        receipts.push(receipt);
        passed_count += passed.len();
        for building in plan.buildings {
            let mut survey = requested
                .remove(&building.model)
                .context("Missing requested native building")?;
            survey.slots.retain(|slot| passed.contains_key(&slot.id));
            if !survey.slots.is_empty() {
                surveys.insert(building.model, survey);
            }
        }
    }
    centers.retain(|model, _| surveys.contains_key(model));
    println!(
        "{} buildings and {} slots approved by {} native batches",
        surveys.len(),
        passed_count,
        receipts.len()
    );
    Ok(AcceptedBatches {
        surveys,
        centers,
        receipts,
    })
}

pub(crate) fn prepare(config: &Path, output: &Path) -> Result<()> {
    let input: Inputs = read_json(config)?;
    let base = config.parent().context("Batch input has no parent")?;
    if !input.native_batches.is_empty() {
        return prepare_groups(&input, base, output);
    }
    let native = native_world(&input, base)?;
    let requests = requests(&input, base, &native, &[&input.probe_placements])?;
    let plan = requests
        .plans
        .first()
        .context("Missing native batch plan")?;
    write_json(output, plan)?;
    println!(
        "Prepared {} buildings and {} floor points for the native batch",
        plan.buildings.len(),
        plan.buildings.iter().map(|b| b.points.len()).sum::<usize>()
    );
    Ok(())
}

fn prepare_groups(input: &Inputs, base: &Path, output: &Path) -> Result<()> {
    ensure!(
        !output.exists() && !output.is_symlink(),
        "Use a new native batch plan directory"
    );
    let groups = proof_groups(input)?;
    let mut names = BTreeSet::new();
    let mut files = Vec::with_capacity(groups.len());
    for (_, proof) in &groups {
        let name = proof
            .plan
            .file_name()
            .and_then(|part| part.to_str())
            .context("Missing native batch plan name")?;
        ensure!(
            name.strip_suffix(".json").is_some_and(loot::valid_key)
                && names.insert(name)
                && std::path::absolute(base.join(&proof.plan))? == std::path::absolute(output.join(name))?,
            "Native batch plan paths must name distinct JSON files in the requested output directory"
        );
        files.push(name);
    }
    let native = native_world(input, base)?;
    let placements: Vec<_> = groups.iter().map(|(paths, _)| *paths).collect();
    let requests = requests(input, base, &native, &placements)?;
    let scratch = output.with_extension(format!("part.{}", std::process::id()));
    fs::create_dir(&scratch)?;
    let result = (|| {
        for (plan, name) in requests.plans.iter().zip(files) {
            write_json(&scratch.join(name), plan)?;
        }
        ensure!(
            !output.exists() && !output.is_symlink(),
            "Native batch plan directory appeared during preparation"
        );
        fs::rename(&scratch, output)?;
        println!(
            "Prepared {} native loot probe batches",
            requests.plans.len()
        );
        Ok(())
    })();
    if result.is_err() {
        fs::remove_dir_all(&scratch)?;
    }
    result
}

pub(crate) fn export_points(config: &Path, output: &Path) -> Result<()> {
    let input: Inputs = read_json(config)?;
    let base = config.parent().context("Batch input has no parent")?;
    let groups = proof_groups(&input)?;
    ensure!(
        !groups.is_empty(),
        "Include a completed nativeBatch or nativeBatches"
    );
    let native = native_world(&input, base)?;
    let accepted = accepted_surveys(&input, base, &native, &groups)?;
    let points = accepted
        .surveys
        .into_values()
        .flat_map(|survey| {
            survey.slots.into_iter().map(move |slot| {
                let [x, y, z] = slot.position;
                (slot.id, (survey.id.clone(), x, y, z))
            })
        })
        .collect();
    loot::write_native_points(&points, output)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(extra: serde_json::Value) -> Inputs {
        let mut input = json!({
            "version": 1, "groupLimit": 12_000, "terrainPbo": "world.pbo",
            "sourceWrp": "world.wrp", "stockMission": "stock", "modelPbos": [],
        });
        input
            .as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        serde_json::from_value(input).unwrap()
    }

    #[test]
    fn batch_groups_keep_each_plan_with_its_own_placements() {
        let input = config(json!({"nativeBatches": [
            {"probePlacements": ["east.json"], "plan": "east-plan.json", "results": "east-results.json"},
            {"probePlacements": ["west1.json", "west2.json"], "plan": "west-plan.json", "results": "west-results.json"}
        ]}));
        let groups = proof_groups(&input).unwrap();
        assert_eq!(groups.len(), 2);
        assert_eq!(groups[0].0, [PathBuf::from("east.json")]);
        assert_eq!(groups[0].1.results, Path::new("east-results.json"));
        assert_eq!(
            groups[1].0,
            [PathBuf::from("west1.json"), PathBuf::from("west2.json")]
        );
        assert_eq!(groups[1].1.plan, Path::new("west-plan.json"));
    }

    #[test]
    fn batch_inputs_preserve_singular_mode_and_reject_mixed_proof_formats() {
        let native_batch = json!({"plan": "east-plan.json", "results": "east-results.json"});
        let native_batches = json!([{"probePlacements": ["west.json"], "plan": "west-plan.json", "results": "west-results.json"}]);
        let input = config(json!({"probePlacements": ["east.json"], "nativeBatch": native_batch}));
        assert_eq!(proof_groups(&input).unwrap().len(), 1);
        let mixed = config(
            json!({"probePlacements": ["east.json"], "nativeBatch": native_batch,
                                  "nativeBatches": native_batches}),
        );
        assert!(proof_groups(&mixed).is_err());
        let mixed = config(json!({"nativeBatches": native_batches, "probes": [
            {"placements": "east.json", "scriptLog": "east.log"}
        ]}));
        assert!(proof_groups(&mixed).is_err());
        let orphan = config(json!({"probePlacements": ["orphan.json"]}));
        assert!(proof_groups(&orphan).is_err());
    }

    fn fixture() -> (BatchPlan, Results) {
        let buildings: Vec<_> = (0..2)
            .map(|i| Building {
                id: format!("building{i}"),
                class_name: format!("Land_example{i}"),
                model: format!("example{i}.p3d"),
                wrp_id: i,
                origin: [100. + f64::from(i), 22., 233.],
                center: [100. + i as f32, 22., 233.],
                points: (0..2)
                    .map(|slot| loot::ProposedSlot {
                        id: format!("building{i}_floor_{slot}"),
                        position: [100. + f64::from(i), 22.05, 233. + f64::from(slot)],
                    })
                    .collect(),
            })
            .collect();
        let results = Results {
            format: FORMAT.into(),
            plan_sha256: "fixture-plan".into(),
            terrain_sha256: "fixture-terrain".into(),
            buildings: buildings
                .iter()
                .rev()
                .map(|building| BuildingResult {
                    id: building.id.clone(),
                    matches: 1,
                    class_name: building.class_name.clone(),
                    origin: building.origin,
                    basis: IDENTITY.map(f64::from),
                    points: building
                        .points
                        .iter()
                        .rev()
                        .map(|slot| {
                            FloorObservation::Sample(PointResult {
                                id: slot.id.clone(),
                                position: slot.position,
                                measured: true,
                                roadway: 22.,
                                terrain: 21.,
                            })
                        })
                        .collect(),
                })
                .collect(),
        };
        (
            BatchPlan {
                format: FORMAT,
                terrain_sha256: "fixture-terrain".into(),
                source_wrp_sha256: "one-wzd".into(),
                baked_wrp_sha256: "baked".into(),
                model_pbos: BTreeMap::new(),
                model_index_sha256: vec![],
                buildings,
            },
            results,
        )
    }

    fn sample(observation: &mut FloorObservation) -> &mut PointResult {
        match observation {
            FloorObservation::Sample(point) => point,
            _ => panic!("expected a floor measurement"),
        }
    }

    #[test]
    fn complete_batch_approves_only_matching_transforms_and_floors() {
        let (plan, mut results) = fixture();
        results.buildings[0].basis[0] = 0.9;
        sample(&mut results.buildings[1].points[0]).terrain = 22.;
        let points = reconcile(&plan, "fixture-plan", results).unwrap();
        assert_eq!(
            points.into_iter().collect::<Vec<_>>(),
            vec![(
                "building0_floor_0".into(),
                ("building0".into(), 100., 22.05, 233.)
            ),]
        );
    }

    #[test]
    fn native_boolean_and_null_slots_are_read_without_approving_missing_evidence() {
        let (plan, mut results) = fixture();
        for (encoded, expected) in [
            (json!(true), Some(true)),
            (json!(1), Some(true)),
            (json!(0), Some(false)),
            (json!(2), None),
        ] {
            let data = json!({"id":"probe", "dayzXYZ":[1,2,3], "measured": encoded,
                              "roadway":2, "terrain":1});
            assert_eq!(
                serde_json::from_value::<PointResult>(data)
                    .ok()
                    .map(|point| point.measured),
                expected
            );
        }
        let absent = sample(&mut results.buildings[0].points[0]).id.clone();
        results.buildings[0].points[0] = serde_json::from_value(json!({})).unwrap();
        assert!(serde_json::from_value::<FloorObservation>(json!({"id": "partial"})).is_err());
        let passed = reconcile(&plan, "fixture-plan", results).unwrap();
        assert_eq!(passed.len(), 3);
        assert!(!passed.contains_key(&absent));
    }

    #[test]
    fn losses_duplicates_and_cross_build_claims_reject_the_batch() {
        let (plan, mut missing) = fixture();
        missing.buildings[0].points.pop();
        assert!(reconcile(&plan, "fixture-plan", missing).is_err());
        let (_, mut duplicate) = fixture();
        let second = sample(&mut duplicate.buildings[0].points[1]).id.clone();
        sample(&mut duplicate.buildings[0].points[0]).id = second;
        assert!(reconcile(&plan, "fixture-plan", duplicate).is_err());
        let (_, mut wrong_terrain) = fixture();
        wrong_terrain.terrain_sha256 = "other-terrain".into();
        assert!(reconcile(&plan, "fixture-plan", wrong_terrain).is_err());
        let (_, wrong_plan) = fixture();
        assert!(reconcile(&plan, "other-plan", wrong_plan).is_err());
        let (_, mut wrong_pos) = fixture();
        sample(&mut wrong_pos.buildings[0].points[0]).position[0] += 1.;
        assert!(reconcile(&plan, "fixture-plan", wrong_pos).is_err());
    }
}
