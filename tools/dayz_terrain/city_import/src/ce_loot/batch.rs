use super::*;
use serde::Serialize;

const MAX_BUILDINGS: usize = 1_024;
const MAX_POINTS: usize = 12_288;
const FORMAT: &str = "berlin-native-loot-batch-1";

#[derive(Deserialize)]
pub(super) struct ProofFiles {
    pub(super) plan: PathBuf,
    pub(super) results: PathBuf,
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
    points: Vec<PointResult>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct PointResult {
    id: String,
    #[serde(rename = "dayzXYZ")]
    position: [f64; 3],
    measured: bool,
    roadway: f64,
    terrain: f64,
}

fn request(
    input: &Inputs,
    base: &Path,
    native: &NativeWorld,
) -> Result<(BatchPlan, BTreeMap<String, Surveyed>)> {
    ensure!(
        input.version == 1
            && input.probes.is_empty()
            && (1..=MAX_PROBES).contains(&input.probe_placements.len())
            && (1..=MAX_PROBES).contains(&input.model_indexes.len())
            && (1..=MAX_PROBES).contains(&input.model_pbos.len()),
        "Native loot batches need source placements and pinned city indexes and PBOs"
    );
    let indexed = indexed_models(&input.model_indexes, base)?;
    let mut surveys = BTreeMap::new();
    let mut building_ids = BTreeSet::new();
    let mut slot_ids = BTreeSet::new();
    for placement in &input.probe_placements {
        for building in read_placement(&base.join(placement))?.buildings {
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
            add_survey(building, Some(&indexed), &mut surveys, &mut building_ids)?;
            ensure!(
                surveys.len() <= MAX_BUILDINGS && slot_ids.len() <= MAX_POINTS,
                "Native loot batch exceeds {MAX_BUILDINGS} buildings or {MAX_POINTS} points"
            );
        }
    }
    ensure!(!surveys.is_empty(), "Native loot batch is empty");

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
    let mut buildings = BTreeMap::new();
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
                buildings.insert(path, building).is_none(),
                "Repeated surveyed placement {model}"
            );
        }
        Ok(())
    })?;
    ensure!(
        buildings.len() == surveys.len(),
        "Some requested buildings are missing from the checked WRP"
    );
    Ok((
        BatchPlan {
            format: FORMAT,
            terrain_sha256: native.terrain_sha.clone(),
            source_wrp_sha256: native.terrain.sha256(),
            baked_wrp_sha256: native.baked_sha.clone(),
            model_pbos,
            model_index_sha256: input
                .model_indexes
                .iter()
                .map(|p| p.sha256.clone())
                .collect(),
            buildings: buildings.into_values().collect(),
        },
        surveys,
    ))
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
        for point in row.points {
            ensure!(
                points.insert(point.id.clone(), point).is_none(),
                "Repeated native slot result"
            );
        }
        for point in &building.points {
            let evidence = points
                .remove(&point.id)
                .with_context(|| format!("Missing native result for {}", point.id))?;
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
    }
    Ok(passed)
}

pub(super) struct AcceptedBatch {
    pub(super) surveys: BTreeMap<String, Surveyed>,
    pub(super) plan_sha256: String,
    pub(super) results_sha256: String,
}

pub(super) fn accepted_surveys(
    input: &Inputs,
    base: &Path,
    native: &NativeWorld,
    proof: &ProofFiles,
) -> Result<AcceptedBatch> {
    let (plan, mut surveys) = request(input, base, native)?;
    let mut manifest = serde_json::to_vec(&plan)?;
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
    let passed = reconcile(&plan, &plan_sha256, serde_json::from_slice(&results)?)?;
    surveys.retain(|_, survey| {
        survey.slots.retain(|slot| passed.contains_key(&slot.id));
        !survey.slots.is_empty()
    });
    println!(
        "{} buildings and {} slots approved by native batch",
        surveys.len(),
        passed.len()
    );
    Ok(AcceptedBatch {
        surveys,
        plan_sha256,
        results_sha256: format!("{:x}", Sha256::digest(&results)),
    })
}

pub(crate) fn prepare(config: &Path, output: &Path) -> Result<()> {
    let input: Inputs = read_json(config)?;
    let base = config.parent().context("Batch input has no parent")?;
    let native = native_world(&input, base)?;
    let (plan, _) = request(&input, base, &native)?;
    write_json(output, &plan)?;
    println!(
        "Prepared {} buildings and {} floor points for the native batch",
        plan.buildings.len(),
        plan.buildings.iter().map(|b| b.points.len()).sum::<usize>()
    );
    Ok(())
}

pub(crate) fn export_points(config: &Path, output: &Path) -> Result<()> {
    let input: Inputs = read_json(config)?;
    let base = config.parent().context("Batch input has no parent")?;
    let proof = input
        .native_batch
        .as_ref()
        .context("Include nativeBatch.plan and nativeBatch.results")?;
    let native = native_world(&input, base)?;
    let accepted = accepted_surveys(&input, base, &native, proof)?;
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
                        .map(|slot| PointResult {
                            id: slot.id.clone(),
                            position: slot.position,
                            measured: true,
                            roadway: 22.,
                            terrain: 21.,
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

    #[test]
    fn complete_batch_approves_only_matching_transforms_and_floors() {
        let (plan, mut results) = fixture();
        results.buildings[0].basis[0] = 0.9;
        results.buildings[1].points[0].terrain = 22.;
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
    fn losses_duplicates_and_cross_build_claims_reject_the_batch() {
        let (plan, mut missing) = fixture();
        missing.buildings[0].points.pop();
        assert!(reconcile(&plan, "fixture-plan", missing).is_err());
        let (_, mut duplicate) = fixture();
        duplicate.buildings[0].points[0].id = duplicate.buildings[0].points[1].id.clone();
        assert!(reconcile(&plan, "fixture-plan", duplicate).is_err());
        let (_, mut wrong_terrain) = fixture();
        wrong_terrain.terrain_sha256 = "other-terrain".into();
        assert!(reconcile(&plan, "fixture-plan", wrong_terrain).is_err());
        let (_, wrong_plan) = fixture();
        assert!(reconcile(&plan, "other-plan", wrong_plan).is_err());
        let (_, mut wrong_pos) = fixture();
        wrong_pos.buildings[0].points[0].position[0] += 1.;
        assert!(reconcile(&plan, "fixture-plan", wrong_pos).is_err());
    }
}
