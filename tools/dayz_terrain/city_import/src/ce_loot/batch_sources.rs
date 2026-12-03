use super::batch::{MAX_BUILDINGS, MAX_POINTS};
use super::*;

fn write_batch(
    scratch: &Path,
    batches: &mut Vec<serde_json::Value>,
    buildings: &mut Vec<loot::ProposedBuilding>,
    points: &mut usize,
) -> Result<()> {
    ensure!(batches.len() < MAX_PROBES, "Too many native loot batches");
    let name = format!("placements-{:04}.json", batches.len() + 1);
    let path = scratch.join(&name);
    let proposal = loot::ProposedLoot {
        world: "berlinfull".into(),
        buildings: std::mem::take(buildings),
    };
    write_json(&path, &proposal)?;
    batches.push(json!({"placements": name, "sha256": sha(&path)?,
        "buildings": proposal.buildings.len(), "floorPoints": std::mem::take(points)}));
    Ok(())
}

fn collect<'a>(
    sources: impl IntoIterator<Item = &'a Path>,
    scratch: &Path,
) -> Result<(usize, usize, usize)> {
    let (mut manifests, mut batches, mut queued) = (Vec::new(), Vec::new(), Vec::new());
    let (mut ids, mut models, mut points) = (BTreeSet::new(), BTreeSet::new(), BTreeSet::new());
    let mut queued_points = 0;
    for path in sources {
        ensure!(
            fs::metadata(path)?.len() <= XML_LIMIT,
            "Too many placement proof records"
        );
        let bytes = fs::read(path)?;
        let proposal: loot::ProposedLoot = serde_json::from_slice(&bytes)
            .with_context(|| format!("Reading {}", path.display()))?;
        ensure!(
            proposal.world == "berlinfull",
            "Expected BerlinFull loot candidates"
        );
        manifests.push(json!({"path": std::path::absolute(path)?,
            "sha256": format!("{:x}", Sha256::digest(&bytes))}));
        for building in proposal.buildings {
            let count = building.interior.slots.len();
            if count == 0 {
                continue;
            }
            let model = validate_survey_placement(&building, MAX_POINTS)?;
            ensure!(
                ids.insert(building.id.clone()) && models.insert(model),
                "Repeated surveyed building or model {}",
                building.id
            );
            for point in &building.interior.slots {
                ensure!(
                    loot::valid_key(&point.id)
                        && bounded_position(point.position.map(|f| f as f32))
                        && points.insert(point.id.clone()),
                    "Invalid or repeated requested slot {}",
                    point.id
                );
            }
            if queued.len() == MAX_BUILDINGS || queued_points + count > MAX_POINTS {
                write_batch(scratch, &mut batches, &mut queued, &mut queued_points)?;
            }
            queued.push(building);
            queued_points += count;
        }
    }
    ensure!(
        !ids.is_empty(),
        "No surveyed floor points in the placement sources"
    );
    write_batch(scratch, &mut batches, &mut queued, &mut queued_points)?;
    write_json(
        &scratch.join("placement-batches.json"),
        &json!({
            "format": "berlin-loot-placement-batches-1", "world": "berlinfull",
            "sources": manifests, "buildings": ids.len(), "floorPoints": points.len(), "batches": batches,
        }),
    )?;
    Ok((batches.len(), ids.len(), points.len()))
}

pub(crate) fn split<'a>(sources: impl IntoIterator<Item = &'a Path>, output: &Path) -> Result<()> {
    ensure!(
        !output.exists() && !output.is_symlink(),
        "Use a new loot source batch directory"
    );
    let scratch = output.with_extension(format!("part.{}", std::process::id()));
    fs::create_dir(&scratch)?;
    let result = (|| {
        let (batches, buildings, points) = collect(sources, &scratch)?;
        ensure!(
            !output.exists() && !output.is_symlink(),
            "Loot source batch directory appeared"
        );
        fs::rename(&scratch, output)?;
        println!("Prepared {batches} source batches for {buildings} buildings and {points} proposed floor points");
        Ok(())
    })();
    if result.is_err() {
        fs::remove_dir_all(&scratch)?;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_large_buildings_intact_and_enforces_the_batch_point_budget() -> Result<()> {
        let workspace =
            std::env::temp_dir().join(format!("berlin-loot-split-{}", std::process::id()));
        fs::create_dir(&workspace)?;
        let result = (|| {
            let source = workspace.join("placements.json");
            let building = |id: &str, count| loot::ProposedBuilding {
                id: id.into(),
                name: id.into(),
                model: format!("riffy/berlinfull/models/city/tile/{id}.p3d"),
                position: [1000., 30., 1200.],
                interior: loot::ProposedInterior {
                    slots: (0..count)
                        .map(|i| loot::ProposedSlot {
                            id: format!("{id}-{i}"),
                            position: [1001., 30., 1201.],
                        })
                        .collect(),
                },
            };
            write_json(
                &source,
                &loot::ProposedLoot {
                    world: "berlinfull".into(),
                    buildings: vec![
                        building("factory", MAX_POINTS - 50),
                        building("station", 267),
                    ],
                },
            )?;
            let output = workspace.join("output");
            split([source.as_path()], &output)?;
            let manifest: serde_json::Value = read_json(&output.join("placement-batches.json"))?;
            assert_eq!(manifest["batches"][0]["floorPoints"], MAX_POINTS - 50);
            assert_eq!(manifest["batches"][1]["floorPoints"], 267);
            let duplicate = workspace.join("duplicate");
            assert!(split([source.as_path(), source.as_path()], &duplicate).is_err());
            assert!(!duplicate.exists());
            Ok(())
        })();
        fs::remove_dir_all(&workspace)?;
        result
    }
}
