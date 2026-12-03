use crate::{district_coverage, fetch, file_in, read_json, write_json, CRS, HEIGHT_DATUM};
use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};

const STRUCTURE: &str = "urban_structure_2024";
const AGE: &str = "building_age";
const GENERIC_WALL: [f64; 4] = [0.66, 0.60, 0.50, 1.0];
const BLOCK_CELL: f64 = 256.0;

#[derive(Default)]
struct Blocks {
    entries: Vec<(district_coverage::Polygon, Block)>,
    cells: HashMap<[i32; 2], Vec<usize>>,
}

#[derive(Clone, PartialEq, Serialize)]
struct Block {
    id: String,
    code: String,
}

impl Blocks {
    fn read(manifest: &fetch::Manifest, root: &Path, layer: &str, property: &str) -> Result<Self> {
        let mut blocks = Self::default();
        for item in &manifest.sources[layer].artifacts {
            let page = fetch::feature_page(&file_in(root, &item.path)?)?;
            for feature in page["features"]
                .as_array()
                .context("WFS features missing")?
            {
                let Some(code) = feature["properties"][property].as_str() else {
                    continue;
                };
                let id = feature["id"]
                    .as_str()
                    .context("WFS block identity missing")?;
                let block = Block {
                    id: id.into(),
                    code: code.into(),
                };
                for polygon in district_coverage::geometry_polygons(&feature["geometry"])? {
                    let [west, south, east, north] = polygon.bounds();
                    let [left, bottom] = cell([west, south]);
                    let [right, top] = cell([east, north]);
                    let index = blocks.entries.len();
                    blocks.entries.push((polygon, block.clone()));
                    for x in left..=right {
                        for y in bottom..=top {
                            blocks.cells.entry([x, y]).or_default().push(index);
                        }
                    }
                }
            }
        }
        Ok(blocks)
    }

    fn at(&self, point: [f64; 2]) -> Option<&Block> {
        let mut matches = self.cells.get(&cell(point))?.iter().filter_map(|&index| {
            let (shape, block) = &self.entries[index];
            shape.contains(point).then_some(block)
        });
        let first = matches.next()?;
        matches.all(|other| other == first).then_some(first)
    }
}

fn cell(point: [f64; 2]) -> [i32; 2] {
    point.map(|axis| (axis / BLOCK_CELL).floor() as i32)
}

fn palette(structure: &str, age: Option<&Block>) -> Option<(&'static str, [f64; 4])> {
    let style = match structure {
        "1" | "2" | "3" => ("gruenderzeit", [0.77, 0.67, 0.54, 1.0]),
        "4" => ("interwar", [0.66, 0.49, 0.37, 1.0]),
        "5" | "6" | "7" => ("postwar", [0.69, 0.68, 0.64, 1.0]),
        "8" => ("recent_residential", [0.79, 0.78, 0.74, 1.0]),
        "14" => ("commercial", [0.60, 0.62, 0.63, 1.0]),
        "15" | "16" => ("industrial", [0.57, 0.42, 0.35, 1.0]),
        _ => return None,
    };
    let historic = age
        .is_some_and(|item| matches!(item.code.as_str(), "bis 1900" | "1901_1910" | "1911_1920"));
    if style.0 == "gruenderzeit" && historic {
        return Some((style.0, [0.74, 0.63, 0.50, 1.0]));
    }
    Some(style)
}

fn style(
    data: &mut Value,
    structure: &Blocks,
    ages: &Blocks,
) -> Result<BTreeMap<&'static str, usize>> {
    ensure!(
        data["crs"] == CRS && data["verticalCrs"] == HEIGHT_DATUM,
        "Expected Berlin survey coordinates"
    );
    let mut totals = BTreeMap::new();
    for building in data["buildings"]
        .as_array_mut()
        .context("Geometry buildings missing")?
    {
        let [east, north, _] = serde_json::from_value::<[f64; 3]>(building["originUtm"].clone())?;
        let point = [east, north];
        let Some(block) = structure.at(point) else {
            *totals.entry("no_unique_block").or_default() += 1;
            continue;
        };
        let age = ages.at(point);
        let Some((kind, color)) = palette(&block.code, age) else {
            *totals.entry("no_palette_for_block").or_default() += 1;
            continue;
        };
        let surfaces = building["visualSurfaces"]
            .as_array_mut()
            .context("Visual surfaces missing")?;
        let mut styled = 0;
        for surface in surfaces
            .iter_mut()
            .filter(|surface| surface["kind"] == "wall")
        {
            if surface["color"].as_array().is_some_and(|channels| {
                channels.len() == GENERIC_WALL.len()
                    && channels
                        .iter()
                        .zip(GENERIC_WALL)
                        .all(|(value, expected)| value.as_f64() == Some(expected))
            }) {
                surface["color"] = json!(color);
                styled += 1;
            }
        }
        if styled != 0 {
            building["facadeStyle"] = json!({
                "kind": kind, "basis": "reconstructed_from_block_attributes",
                "structure": block, "age": age,
            });
        }
        *totals
            .entry(if styled == 0 { "no_generic_wall" } else { kind })
            .or_default() += 1;
    }
    Ok(totals)
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Receipt {
    input_sha256: String,
    styled_sha256: String,
    source_key: String,
}

fn cache_tile(source: &Path, cache: &Path, geometry: &Value) -> Result<(PathBuf, bool)> {
    let input_sha256 = fetch::sha(source)?;
    let bytes = serde_json::to_vec(geometry)?;
    let styled_sha256 = format!("{:x}", Sha256::digest(&bytes));
    let source_key = format!(
        "{:x}",
        Sha256::digest(format!("{input_sha256}:{styled_sha256}"))
    );
    let tile = source
        .parent()
        .and_then(Path::file_name)
        .context("Geometry tile name missing")?;
    let directory = cache.join(tile);
    fs::create_dir_all(&directory)?;
    let final_dir = directory.join(&source_key);
    let target = final_dir.join("geometry.json");
    if final_dir.is_dir() {
        let receipt: Receipt = read_json(&final_dir.join("receipt.json"))?;
        ensure!(
            receipt.source_key == source_key
                && receipt.input_sha256 == input_sha256
                && receipt.styled_sha256 == styled_sha256
                && receipt.styled_sha256 == fetch::sha(&target)?,
            "Cached geometry has changed: {}",
            target.display()
        );
        return Ok((target, true));
    }

    let staged = directory.join(format!(".{source_key}.{}", std::process::id()));
    fs::create_dir(&staged)?;
    let written = (|| -> Result<()> {
        let staged_geometry = staged.join("geometry.json");
        fs::write(&staged_geometry, &bytes)?;
        write_json(
            &staged.join("receipt.json"),
            &Receipt {
                input_sha256,
                styled_sha256,
                source_key,
            },
        )?;
        fs::rename(&staged, &final_dir)?;
        Ok(())
    })();
    if written.is_err() {
        let _ = fs::remove_dir_all(&staged);
    }
    written?;
    Ok((target, false))
}

fn geometry_files(source: &Path) -> Result<Vec<PathBuf>> {
    if source.is_file() || source.join("geometry.json").is_file() {
        return Ok(vec![if source.is_file() {
            source.to_owned()
        } else {
            source.join("geometry.json")
        }]);
    }
    let mut files = Vec::new();
    for entry in fs::read_dir(source)? {
        let entry = entry?;
        let geometry = entry.path().join("geometry.json");
        if entry.file_name().to_string_lossy().starts_with("LoD2_") && geometry.is_file() {
            files.push(geometry);
        }
    }
    files.sort_unstable();
    ensure!(
        !files.is_empty(),
        "No LoD2 geometry found at {}",
        source.display()
    );
    Ok(files)
}

pub(crate) fn export(
    manifest_path: &Path,
    geometry: &Path,
    cache: &Path,
    report: &Path,
) -> Result<()> {
    let source_root = manifest_path
        .parent()
        .context("Source manifest has no parent")?;
    let manifest: fetch::Manifest = read_json(manifest_path)?;
    manifest.verify_selected(source_root, [STRUCTURE, AGE])?;
    let structure = Blocks::read(&manifest, source_root, STRUCTURE, "ststrnr")?;
    let ages = Blocks::read(&manifest, source_root, AGE, "ueberw_dekade_woh_neu")?;
    let mut tiles = Vec::new();
    for source in geometry_files(geometry)? {
        let mut data = read_json(&source)?;
        let counts =
            style(&mut data, &structure, &ages).with_context(|| source.display().to_string())?;
        let (output, cache_hit) = cache_tile(&source, cache, &data)?;
        tiles.push(json!({"input": source, "geometry": output, "cacheHit": cache_hit, "buildings": counts}));
    }
    write_json(
        report,
        &json!({"format": "riffy-berlin-facade-style-1",
        "sourceManifestSha256": fetch::sha(manifest_path)?, "tiles": tiles}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn styles_only_original_exterior_wall() -> Result<()> {
        let shape = json!({"type":"Polygon","coordinates":[[[389000.,5818000.],[390000.,5818000.],
            [390000.,5819000.],[389000.,5819000.],[389000.,5818000.]]]});
        let polygon = district_coverage::geometry_polygons(&shape)?
            .pop()
            .context("test polygon")?;
        let point = [389200., 5818200.];
        let structure = Blocks {
            entries: vec![(
                polygon,
                Block {
                    id: "sample".into(),
                    code: "1".into(),
                },
            )],
            cells: HashMap::from([(cell(point), vec![0])]),
        };
        let mut data = json!({"crs": CRS, "verticalCrs": HEIGHT_DATUM, "buildings": [{
            "originUtm": [point[0], point[1], 40.], "collisionComponents": ["test"],
            "visualSurfaces": [{"kind":"wall","color": [0.66, 0.6, 0.5, 1]},
                {"kind":"roof","color": GENERIC_WALL}, {"kind":"wall","color":[0.2,0.2,0.2,1.0]}]
        }]});
        let before = data.clone();
        assert_eq!(
            style(&mut data, &structure, &Blocks::default())?["gruenderzeit"],
            1
        );
        assert_ne!(
            data["buildings"][0]["visualSurfaces"][0],
            before["buildings"][0]["visualSurfaces"][0]
        );
        assert_eq!(
            &data["buildings"][0]["visualSurfaces"].as_array().unwrap()[1..],
            &before["buildings"][0]["visualSurfaces"].as_array().unwrap()[1..]
        );
        assert_eq!(
            data["buildings"][0]["collisionComponents"],
            before["buildings"][0]["collisionComponents"]
        );
        Ok(())
    }

    #[test]
    fn cache_tracks_exact_input_even_if_derived_bytes_match() -> Result<()> {
        let temporary =
            std::env::temp_dir().join(format!("riffy-facade-cache-{}", std::process::id()));
        let source_root = temporary.join("LoD2_389_5818");
        fs::create_dir_all(&source_root)?;
        let source = source_root.join("geometry.json");
        let cache = temporary.join("cache");
        let geometry = json!({"buildings": []});

        fs::write(&source, "{\"buildings\":[]}")?;
        let (first, cached) = cache_tile(&source, &cache, &geometry)?;
        assert!(!cached);
        fs::write(&source, "{\n  \"buildings\": []\n}")?;
        let (second, cached) = cache_tile(&source, &cache, &geometry)?;
        assert!(!cached);
        assert_ne!(first, second);
        assert_eq!(fs::read(first)?, fs::read(&second)?);
        assert_eq!(cache_tile(&source, &cache, &geometry)?, (second, true));
        fs::remove_dir_all(temporary)?;
        Ok(())
    }
}
