use anyhow::{bail, ensure, Context, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::env;
use std::fs::{File, OpenOptions};
use std::io::{BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};

mod als;
mod canopy;
mod ce_loot;
mod checkpoint;
mod district_coverage;
mod fetch;
mod loot;
mod models;
mod road_plan;
mod survey_batch;
mod tree_plan;
mod trees;
mod urban;
mod world;

const CRS: &str = "EPSG:25833";
const HEIGHT_DATUM: &str = "DHHN2016";
const ORIGIN: [f64; 2] = [368_000.0, 5_796_000.0];
const WORLD_SIZE: f64 = 49_152.0;

#[derive(Clone, Copy, Deserialize, Serialize)]
struct Bounds([f64; 4]);

impl Bounds {
    fn entire_world() -> Self {
        Self([
            ORIGIN[0],
            ORIGIN[1],
            ORIGIN[0] + WORLD_SIZE,
            ORIGIN[1] + WORLD_SIZE,
        ])
    }

    fn validate(self) -> Result<Self> {
        let [w, s, e, n] = self.0;
        let [min_e, min_n, max_e, max_n] = Self::entire_world().0;
        ensure!(
            w >= min_e && s >= min_n && e <= max_e && n <= max_n && w < e && s < n,
            "Bounds must be inside the BerlinFull frame in EPSG:25833"
        );
        Ok(self)
    }

    fn overlaps(self, other: Self) -> bool {
        self.0[0] < other.0[2]
            && self.0[1] < other.0[3]
            && self.0[2] > other.0[0]
            && self.0[3] > other.0[1]
    }
}

fn read_json<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    let file = File::open(path).with_context(|| format!("Opening {}", path.display()))?;
    serde_json::from_reader(BufReader::new(file))
        .with_context(|| format!("Reading {}", path.display()))
}

fn write_json<T: Serialize>(path: &Path, value: &T) -> Result<()> {
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .with_context(|| format!("Creating {}", path.display()))?;
    let mut buffer = BufWriter::new(file);
    serde_json::to_writer(&mut buffer, value)?;
    buffer.write_all(b"\n")?;
    buffer.flush().context("Flushing JSON")
}

fn parse_fetch(args: &[String]) -> Result<(Bounds, BTreeSet<&str>)> {
    let mut bounds = Bounds::entire_world();
    let mut sources = BTreeSet::new();
    let mut args = args;
    while let Some((flag, rest)) = args.split_first() {
        match (flag.as_str(), rest) {
            ("--only", [source, remaining @ ..]) => {
                ensure!(fetch::is_source(source), "Unknown source {source}");
                sources.insert(source.as_str());
                args = remaining;
            }
            ("--bounds", [w, s, e, n, remaining @ ..]) => {
                bounds = Bounds([w.parse()?, s.parse()?, e.parse()?, n.parse()?]).validate()?;
                args = remaining;
            }
            _ => bail!("Unexpected or incomplete download option {flag}"),
        }
    }
    Ok((bounds, sources))
}

fn main() -> Result<()> {
    let args: Vec<String> = env::args().skip(1).collect();
    match args.as_slice() {
        [cmd, cache, options @ ..] if cmd == "inventory" || cmd == "fetch" => {
            let (bounds, sources) = parse_fetch(options)?;
            fetch::collect(Path::new(cache), bounds, &sources, cmd == "fetch")
        }
        [cmd, manifest] if cmd == "verify" => fetch::verify(Path::new(manifest)),
        [cmd, source, output] if cmd == "als-tile" => als::run(Path::new(source), Path::new(output)),
        [cmd, source, member, output] if cmd == "als-member" => {
            als::run_zip(Path::new(source), member, Path::new(output))
        }
        [cmd, manifest, cache, report, options @ ..] if cmd == "als-batch" => {
            let (bounds, sources) = parse_fetch(options)?;
            ensure!(sources.is_empty(), "als-batch only accepts --bounds");
            survey_batch::export(Path::new(manifest), Path::new(cache), Path::new(report), bounds)
        }
        [cmd, manifest, footprints, hydrology, depths, output] if cmd == "district-coverage" => {
            district_coverage::export(
                Path::new(manifest), Path::new(footprints), Path::new(hydrology),
                Path::new(depths), Path::new(output),
            )
        }
        [cmd, sources, geometry, cache, report] if cmd == "style-buildings" => {
            urban::export(Path::new(sources), Path::new(geometry), Path::new(cache), Path::new(report))
        }
        [cmd, manifest, dgm, output] if cmd == "trees" => {
            trees::export(Path::new(manifest), Path::new(dgm), Path::new(output))
        }
        [cmd, manifest, tile, wrp, output] if cmd == "canopy" => {
            canopy::export(Path::new(manifest), tile, Path::new(wrp), Path::new(output))
        }
        [cmd, rasters, vectors, osm, wrp, output, options @ ..] if cmd == "canopy-bulk" => canopy::bulk::export(
            Path::new(rasters), Path::new(vectors), Path::new(osm), Path::new(wrp), Path::new(output),
            options,
        ),
        [cmd, official, wrp, stock, forest, base, output, options @ ..] if cmd == "tree-plan" => tree_plan::export(
            Path::new(official), Path::new(wrp), Path::new(stock), Path::new(forest), Path::new(base),
            Path::new(output), options,
        ),
        [cmd, geometry, wrp, models, output] if cmd == "model-plan" => models::prepare(
            Path::new(geometry), Path::new(wrp), Path::new(models), Path::new(output),
        ),
        [cmd, proof, models, output] if cmd == "road-plan" => {
            road_plan::export(Path::new(proof), Path::new(models), Path::new(output))
        }
        [cmd, placements, ce, pbo, output] if cmd == "loot" => {
            loot::export(Path::new(placements), Path::new(ce), Path::new(pbo), Path::new(output))
        }
        [cmd, placements, log, pbo, output] if cmd == "loot-from-probe" => {
            loot::from_native_probe(Path::new(placements), Path::new(log), Path::new(pbo), Path::new(output))
        }
        [cmd, input, output] if cmd == "loot-probe-plan" => {
            ce_loot::batch::prepare(Path::new(input), Path::new(output))
        }
        [cmd, output, first, rest @ ..] if cmd == "loot-source-batches" => {
            let sources = std::iter::once(first).chain(rest).map(Path::new);
            ce_loot::batch_sources::split(sources, Path::new(output))
        }
        [cmd, input, output] if cmd == "loot-from-batch-probe" => {
            ce_loot::batch::export_points(Path::new(input), Path::new(output))
        }
        [cmd, plan, output] if cmd == "ce-loot-plan" => {
            ce_loot::export(Path::new(plan), Path::new(output))
        }
        [cmd, source, plan, models, output] if cmd == "compose" => {
            world::compose(Path::new(source), Path::new(plan), Path::new(models), Path::new(output))
        }
        [cmd, source, compiled] if cmd == "check-bake" => {
            world::check_bake(Path::new(source), Path::new(compiled), false)
        }
        [cmd, source, compiled, flag] if cmd == "check-bake" && flag == "--full" => {
            world::check_bake(Path::new(source), Path::new(compiled), true)
        }
        [cmd, source, compiled, flag] if cmd == "check-bake" && flag == "--physical" => {
            world::check_physical_bake(Path::new(source), Path::new(compiled))
        }
        [cmd, source, output] if cmd == "world-models" => {
            world::model_catalog(Path::new(source), Path::new(output))
        }
        _ => bail!(concat!(
            "riffy-berlin-city inventory CACHE [--only SOURCE] [--bounds W S E N]\n",
            "riffy-berlin-city fetch CACHE [--only SOURCE] [--bounds W S E N]\n",
            "riffy-berlin-city verify MANIFEST.json\n",
            "riffy-berlin-city als-tile SOURCE.las NEW_DIRECTORY\n",
            "riffy-berlin-city als-member SOURCE.zip MEMBER.las NEW_DIRECTORY\n",
            "riffy-berlin-city als-batch MANIFEST.json TILE_CACHE NEW_REPORT.json [--bounds W S E N]\n",
            "riffy-berlin-city district-coverage SOURCE_MANIFEST.json FOOTPRINT_INDEX HYDROLOGY_DIR DEPTH_BANDS.gpkg NEW_REPORT.json\n",
            "riffy-berlin-city style-buildings SOURCE_MANIFEST.json GEOMETRY_ROOT STYLE_CACHE NEW_REPORT.json\n",
            "riffy-berlin-city trees MANIFEST.json SOURCE.wrp NEW_TREES.tsv\n",
            "riffy-berlin-city canopy MANIFEST.json EKM_NKM SOURCE.wrp NEW_DIRECTORY\n",
            "riffy-berlin-city canopy-bulk RASTERS.json VECTORS.json OSM_COVERAGE_DIRECTORY SOURCE.wrp NEW_DIRECTORY [--buildings BUILDINGS.json] [--max-vector-blocks N] [--max-tiles N]\n",
            "riffy-berlin-city tree-plan OFFICIAL.json SOURCE.wrp STOCK_TREE_TEXT FOREST_DIR_OR_- BASE_PLAN_OR_- NEW_DIRECTORY [--max-phases N]\n",
            "riffy-berlin-city model-plan GEOMETRY_ROOT SOURCE.wrp STOCK_MODEL_ROOT NEW_DIRECTORY\n",
            "riffy-berlin-city road-plan FIT.json STOCK_MODEL_ROOT NEW_ROAD_PLACEMENTS.tsv\n",
            "riffy-berlin-city loot LOOT_POINTS.tsv CE_PLAN_DIRECTORY_OR_IDS.txt SIGNED_TERRAIN.pbo NEW_CATALOG.json\n",
            "riffy-berlin-city loot-from-probe PLACEMENTS.json DAYZ_SCRIPT.log SIGNED_TERRAIN.pbo NEW_LOOT_POINTS.tsv\n",
            "riffy-berlin-city loot-probe-plan INPUT.json NEW_BATCH_PLAN.json\n",
            "riffy-berlin-city loot-source-batches NEW_DIRECTORY PLACEMENTS.json [PLACEMENTS.json ...]\n",
            "riffy-berlin-city loot-from-batch-probe INPUT.json NEW_LOOT_POINTS.tsv\n",
            "riffy-berlin-city ce-loot-plan INPUT.json NEW_DIRECTORY\n",
            "riffy-berlin-city compose SOURCE.wrp IMPORT_PLAN.json COMPILED_MODEL_ROOT NEW_WORLD.wrp\n",
            "riffy-berlin-city check-bake SOURCE.wrp COMPILED.wrp [--full | --physical]\n",
            "riffy-berlin-city world-models SOURCE.wrp NEW_MODEL_PATHS.txt",
        )),
    }
}

fn file_in(root: &Path, relative: &str) -> Result<PathBuf> {
    let path = Path::new(relative);
    ensure!(
        !relative.is_empty()
            && path
                .components()
                .all(|part| matches!(part, std::path::Component::Normal(_))),
        "Unsafe cache path {relative:?}"
    );
    Ok(root.join(path))
}
