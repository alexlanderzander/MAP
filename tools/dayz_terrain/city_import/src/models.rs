use crate::{
    read_json,
    world::{float, model_info, Placement, Terrain},
    write_json, ORIGIN,
};
use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs::{self, File};
use std::path::Path;

type Point = [f64; 2];
type Ring = Vec<Point>;
type Polygon = Vec<Ring>;

const CELL: f64 = 100.0;
const OLD_STOCK: &[&str] = &[
    "house_1w03.p3d",
    "houseblock_2f1.p3d",
    "houseblock_3f1.p3d",
    "workshop3.p3d",
    "t_betulapendula_2f.p3d",
    "t_pinussylvestris_2f.p3d",
];

#[derive(Deserialize)]
struct Models {
    world: String,
    crs: String,
    buildings: Vec<Building>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Building {
    id: String,
    name: String,
    model: String,
    #[serde(rename = "dayzXYZ")]
    dayz_xyz: [f64; 3],
    footprint_utm: Value,
    interior: Interior,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Interior {
    #[serde(default)]
    loot_slots: Vec<Slot>,
}

#[derive(Deserialize)]
struct Slot {
    id: String,
    #[serde(rename = "dayzXYZ")]
    dayz_xyz: [f64; 3],
}

#[derive(Serialize)]
struct Loot<'a> {
    id: &'a str,
    building_id: &'a str,
    x: f64,
    y: f64,
    z: f64,
    item: &'a str,
}

fn point_in_ring([x, y]: Point, ring: &[Point]) -> bool {
    ring.iter()
        .zip(ring.iter().cycle().skip(1))
        .take(ring.len())
        .fold(false, |inside, (a, b)| {
            if (a[1] > y) != (b[1] > y) && x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0] {
                !inside
            } else {
                inside
            }
        })
}

fn contains(p: Point, polygon: &Polygon) -> bool {
    point_in_ring(p, &polygon[0]) && !polygon[1..].iter().any(|hole| point_in_ring(p, hole))
}

fn crosses(a: Point, b: Point, c: Point, d: Point) -> bool {
    let cross = |a: Point, b: Point, c: Point| {
        (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    };
    cross(a, b, c) * cross(a, b, d) < 0.0 && cross(c, d, a) * cross(c, d, b) < 0.0
}

fn intersects(poly: &Polygon, quad: &[Point; 4]) -> bool {
    quad.iter().any(|p| contains(*p, poly))
        || poly[0].iter().any(|p| point_in_ring(*p, quad))
        || poly
            .iter()
            .flat_map(|ring| {
                ring.iter()
                    .zip(ring.iter().cycle().skip(1))
                    .take(ring.len())
            })
            .any(|(a, b)| (0..4).any(|i| crosses(*a, *b, quad[i], quad[(i + 1) % 4])))
}

fn bounds(points: &[Point]) -> (Point, Point) {
    let mut min = [f64::INFINITY; 2];
    let mut max = [f64::NEG_INFINITY; 2];
    for p in points {
        for i in 0..2 {
            min[i] = min[i].min(p[i]);
            max[i] = max[i].max(p[i]);
        }
    }
    (min, max)
}

fn keys(points: &[Point]) -> impl Iterator<Item = (i32, i32)> {
    let (a, b) = bounds(points);
    let cell = |v: f64| (v / CELL).floor() as i32;
    (cell(a[0])..=cell(b[0])).flat_map(move |x| (cell(a[1])..=cell(b[1])).map(move |z| (x, z)))
}

fn polygons(value: Value) -> Result<Vec<Polygon>> {
    let mut data = match value["type"].as_str() {
        Some("Polygon") => vec![serde_json::from_value::<Polygon>(
            value["coordinates"].clone(),
        )?],
        Some("MultiPolygon") => serde_json::from_value(value["coordinates"].clone())?,
        _ => bail!("Expected Polygon/MultiPolygon for city footprints"),
    };
    for poly in &mut data {
        ensure!(!poly.is_empty(), "Missing exterior footprint");
        for ring in poly {
            ensure!(ring.len() >= 4, "Invalid footprint ring");
            for point in ring {
                point[0] -= ORIGIN[0];
                point[1] -= ORIGIN[1];
                ensure!(
                    point.iter().all(|v| v.is_finite() && v.abs() < 60_000.0),
                    "Misprojected footprint"
                );
            }
        }
    }
    ensure!(!data.is_empty(), "Empty city footprint");
    Ok(data)
}

fn placements(root: &Path) -> Result<Vec<std::path::PathBuf>> {
    if root.is_file() {
        return Ok(vec![root.to_owned()]);
    }
    let mut inputs = Vec::new();
    for child in fs::read_dir(root)? {
        let path = child?.path();
        if path.is_dir() {
            let file = path.join("placements.json");
            if file.is_file() {
                inputs.push(file);
            }
        }
    }
    inputs.sort();
    ensure!(!inputs.is_empty(), "No generated city placement manifests");
    Ok(inputs)
}

pub fn prepare(geometry: &Path, source: &Path, stock_root: &Path, output: &Path) -> Result<()> {
    let terrain = Terrain::read(source)?;
    let inputs = placements(geometry)?;
    type Proxy = (u32, [Point; 4]);
    let mut indexed = HashMap::<_, Vec<usize>>::new();
    let mut proxies = Vec::<Proxy>::new();
    let mut stock = HashMap::new();
    terrain.placements(|id, path, raw| {
        let canonical = path.to_ascii_lowercase().replace('\\', "/");
        let model = canonical
            .rsplit('/')
            .next()
            .context("Missing WRP model name")?;
        if !canonical.starts_with("dz/") || !OLD_STOCK.contains(&model) {
            return Ok(());
        }
        let anchor = [f64::from(float(raw, 36)?), f64::from(float(raw, 44)?)];
        let [a, b, c, d] = [
            float(raw, 0)?,
            float(raw, 24)?,
            float(raw, 8)?,
            float(raw, 32)?,
        ]
        .map(f64::from);
        if !stock.contains_key(&canonical) {
            stock.insert(canonical.clone(), model_info(stock_root, &canonical)?);
        }
        let quad = stock[&canonical]
            .corners
            .map(|[u, v]| [anchor[0] + a * u + b * v, anchor[1] + c * u + d * v]);
        for key in keys(&quad) {
            indexed.entry(key).or_default().push(proxies.len());
        }
        proxies.push((id, quad));
        Ok(())
    })?;
    let mut new_ids = HashSet::new();
    let mut names = HashSet::new();
    let mut removals = BTreeSet::new();
    fs::create_dir(output)?;
    let mut table = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .from_writer(File::create(output.join("models.tsv"))?);
    let mut loot = csv::WriterBuilder::new()
        .delimiter(b'\t')
        .from_path(output.join("loot-candidates.tsv"))?;
    let mut loot_count = 0;
    for file in inputs {
        let data: Models = read_json(&file)?;
        ensure!(
            data.world == "berlinfull" && data.crs == crate::CRS,
            "Invalid city placement CRS"
        );
        for building in data.buildings {
            ensure!(
                new_ids.insert(building.id.clone()) && names.insert(building.name.clone()),
                "Duplicate city building {}",
                building.id
            );
            for polygon in polygons(building.footprint_utm)? {
                for index in keys(&polygon[0])
                    .filter_map(|key| indexed.get(&key))
                    .flatten()
                {
                    let (id, quad) = &proxies[*index];
                    if !removals.contains(id) && intersects(&polygon, quad) {
                        removals.insert(*id);
                    }
                }
            }
            let [x, y, z] = building.dayz_xyz;
            table.serialize(Placement {
                id: building.id.clone(),
                model: building.model.replace('\\', "/"),
                x,
                y,
                z,
                yaw: 0.0,
                scale: 1.0,
                height: None,
                pitch: 0.0,
                roll: 0.0,
            })?;
            for slot in building.interior.loot_slots.iter().take(1) {
                let [x, y, z] = slot.dayz_xyz;
                loot.serialize(Loot {
                    id: &slot.id,
                    building_id: &building.id,
                    x,
                    y,
                    z,
                    item: "BandageDressing",
                })?;
                loot_count += 1;
            }
        }
    }
    let building_count = new_ids.len();
    ensure!(building_count > 0, "No city buildings for this plan");
    terrain.placements(|id, path, _| {
        let model = path
            .rsplit(['/', '\\'])
            .next()
            .context("Missing WRP model name")?;
        let model = model.to_ascii_lowercase();
        if model
            .strip_suffix(".p3d")
            .is_some_and(|stem| names.contains(stem))
        {
            removals.insert(id);
        }
        Ok(())
    })?;
    table.flush()?;
    loot.flush()?;
    write_json(
        &output.join("import-plan.json"),
        &serde_json::json!({
            "version": 1, "remove_ids": removals, "placements": ["models.tsv"],
            "source_wrp_sha256": terrain.sha256(),
        }),
    )?;
    write_json(
        &output.join("review.json"),
        &serde_json::json!({
            "newBuildings": building_count, "removedConflicts": removals.len(),
            "lootCandidateBuildings": loot_count, "nativeLootTest": "pending"
        }),
    )?;
    println!(
        "{} official buildings, {} removed proxy overlaps, {} unverified loot candidates",
        building_count,
        removals.len(),
        loot_count
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_proxies_in_courtyards_and_removes_crossing_models() {
        let footprint = vec![
            vec![
                [0.0, 0.0],
                [30.0, 0.0],
                [30.0, 30.0],
                [0.0, 30.0],
                [0.0, 0.0],
            ],
            vec![
                [10.0, 10.0],
                [20.0, 10.0],
                [20.0, 20.0],
                [10.0, 20.0],
                [10.0, 10.0],
            ],
        ];
        let courtyard = [[12.0, 12.0], [18.0, 12.0], [18.0, 18.0], [12.0, 18.0]];
        let wall = [[-1.0, 4.0], [12.0, 4.0], [12.0, 8.0], [-1.0, 8.0]];
        assert!(!intersects(&footprint, &courtyard));
        assert!(intersects(&footprint, &wall));
    }
}
