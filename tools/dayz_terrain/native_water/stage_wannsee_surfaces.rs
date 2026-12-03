use anyhow::{bail, ensure, Context, Result};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::{Path, PathBuf};

const PLAN_HASH: &str = "efc9ab9d48481e5ffc7d38403a0ce5cfe12b77156fcbd9d69e6b99729eca225f";
const HAVEL_26: &str = "acab894b9a6e6bdb2ad1d2dc63e225a0fd4914e2fdefb985f1bbe2464c91e19a";
const WORLD_PROOF: &str = "0847146b082a058477a5c41fa7c0577c4136c0556909cf67671af64e51dec446";
const PILOT_PROOF: &str = "2089b54200fb4c28b49086fc4b85787efcf83966b15da25f79542c8c790f4df0";
const CRS: &str = "urn:ogc:def:crs:EPSG::25833";
const ORIGIN: [f64; 2] = [368_000., 5_796_000.];
const WANNSEE_PILOT: [f64; 3] = [7_776., 29.410, 14_196.];
const STOCK_MODEL: &str = "dz/water/ponds/lake_50x50.p3d";
const HALF_STOCK_SIDE: f64 = 26.;
const REACH: &str = "wannsee_adjacent";
type GridPoint = [i32; 2];

fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}

fn read(path: &Path) -> Result<(Value, String)> {
    let data = fs::read(path).with_context(|| format!("Reading {}", path.display()))?;
    let sha = digest(&data);
    let value =
        serde_json::from_slice(&data).with_context(|| format!("Parsing {}", path.display()))?;
    Ok((value, sha))
}

fn write(path: &Path, data: &Value) -> Result<String> {
    let mut bytes = serde_json::to_vec_pretty(data)?;
    bytes.push(b'\n');
    fs::write(path, &bytes)?;
    Ok(digest(&bytes))
}

fn file_digest(path: &Path) -> Result<String> {
    let mut input = BufReader::new(File::open(path)?);
    let mut digest = Sha256::new();
    let mut buffer = [0; 65536];
    loop {
        let length = input.read(&mut buffer)?;
        if length == 0 {
            return Ok(format!("{:x}", digest.finalize()));
        }
        digest.update(&buffer[..length]);
    }
}

fn pair(value: &Value) -> Result<[f64; 2]> {
    let coordinates = value.as_array().context("Expected coordinate pair")?;
    ensure!(coordinates.len() == 2, "Expected XY coordinates");
    Ok([
        coordinates[0].as_f64().context("Missing easting")?,
        coordinates[1].as_f64().context("Missing northing")?,
    ])
}

fn grid_ring(value: &Value, origin: [f64; 2]) -> Result<Vec<GridPoint>> {
    let points = value
        .as_array()
        .context("Missing coarse stock outline")?
        .iter()
        .map(|point| {
            let [x, y] = pair(point)?;
            let indices = [
                (x - origin[0]) / HALF_STOCK_SIDE,
                (y - origin[1]) / HALF_STOCK_SIDE,
            ];
            ensure!(
                indices
                    .iter()
                    .all(|index| index.fract() == 0. && index.abs() < 64.),
                "Coarse stock outline does not match the bounded pilot grid"
            );
            Ok(indices.map(|index| index as i32))
        })
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        points.len() >= 4
            && points.first() == points.last()
            && points
                .windows(2)
                .all(|p| p[0][0] == p[1][0] || p[0][1] == p[1][1]),
        "Expected closed rectilinear stock outline on the 26 m grid"
    );
    Ok(points)
}

fn ring_contains_cell(ring: &[GridPoint], [x, y]: GridPoint) -> bool {
    let mut inside = false;
    for pair in ring.windows(2) {
        let [[x1, y1], [_, y2]] = [pair[0], pair[1]];
        if (y1 > y) != (y2 > y) && x < x1 {
            inside = !inside;
        }
    }
    inside
}

// Each boundary is grid-aligned, so testing a cell center is equivalent to
// classifying the complete cell interior. Restore the original 52 m squares
// before emitting any remaining 26 m squares.
fn stock_layout(geometry: &Value, origin: [f64; 2]) -> Result<Vec<(GridPoint, i32)>> {
    let coords = &geometry["coordinates"];
    let parts: &[Value] = match geometry["type"].as_str() {
        Some("Polygon") => std::slice::from_ref(coords),
        Some("MultiPolygon") => coords
            .as_array()
            .context("Missing coarse stock MultiPolygon")?,
        _ => bail!("Unexpected coarse stock union geometry"),
    };
    let mut occupied = BTreeSet::new();
    for part in parts {
        let rings = part
            .as_array()
            .context("Missing coarse stock rings")?
            .iter()
            .map(|value| grid_ring(value, origin))
            .collect::<Result<Vec<_>>>()?;
        let exterior = rings.first().context("Empty coarse stock part")?;
        let limits = |axis| {
            let values = exterior.iter().map(|point: &GridPoint| point[axis]);
            values.clone().min().unwrap()..values.max().unwrap()
        };
        for x in limits(0) {
            for y in limits(1) {
                let cell = [x, y];
                if ring_contains_cell(exterior, cell)
                    && !rings[1..].iter().any(|ring| ring_contains_cell(ring, cell))
                {
                    ensure!(occupied.insert(cell), "Overlapping coarse stock components");
                }
            }
        }
    }
    let parents: BTreeSet<_> = occupied
        .iter()
        .map(|point| point.map(|index| index.div_euclid(2) * 2))
        .collect();
    let mut result = Vec::new();
    for [x, y] in parents {
        let siblings = [[x, y], [x + 1, y], [x, y + 1], [x + 1, y + 1]];
        ensure!(
            siblings[0] != [0, 0],
            "Coarse candidate overlaps the existing pilot"
        );
        if siblings.iter().all(|cell| occupied.contains(cell)) {
            result.push(([x, y], 2));
            for cell in siblings {
                occupied.remove(&cell);
            }
        }
    }
    result.extend(occupied.into_iter().map(|point| (point, 1)));
    Ok(result)
}

fn stage(source: &Path, world: &Path, pilot_proof: &Path, output: &Path) -> Result<()> {
    let (plan, plan_sha) = read(&source.join("candidate-proof.json"))?;
    let (preview, preview_sha) = read(&source.join("coarser-custom-surface-source.json"))?;
    let (geometry, geometry_sha) = read(&source.join("geometry-epsg25833.geojson"))?;
    ensure!(
        plan_sha == PLAN_HASH
            && plan["coarserCustomSourceSha256"] == preview_sha
            && plan["geometrySha256"] == geometry_sha
            && geometry["crs"]["properties"]["name"] == CRS
            && preview["format"] == "riffy-wannsee-adjacent-custom-surface-preview-v1"
            && preview["stageMNHN"] == WANNSEE_PILOT[1],
        "Source differs from the verified coarser Wannsee extension"
    );
    let (binding, binding_sha) = read(&world.join("terrain-equivalence-proof.json"))?;
    let (world_proof, world_proof_sha) = read(&world.join("verified-world.json"))?;
    ensure!(
        world_proof_sha == WORLD_PROOF
            && world_proof["scopedTerrainEquivalenceSha256"] == binding_sha
            && binding["sourceWrpSha256"] == plan["sourceSha256"]["terrain"]
            && binding["editableWrpSha256"] == HAVEL_26
            && world_proof["editableWrpSha256"] == HAVEL_26
            && binding["terrainAndMaterialsByteIdenticalToHavelSource"] == true
            && binding["terrainAndMaterialPrefixSha256"]
                == world_proof["terrainAndMaterialPrefixSha256"]
            && file_digest(&world.join("berlinfull.wrp"))? == HAVEL_26,
        "Invalid Havel-25 to Havel-26 terrain equivalence or WRP"
    );
    let (pilot, pilot_sha) = read(pilot_proof)?;
    let pilot_model = &pilot["staticModelInventory"]["wannseeExactStockPlacements"][0];
    ensure!(
        pilot_sha == PILOT_PROOF
            && pilot["publicSignatureVerified"] == true
            && pilot["editableWrpSha256"] == HAVEL_26
            && pilot["staticModelInventory"]["stockLakeObjectCount"] == 1
            && pilot_model["objectId"] == 33842928
            && pilot_model["requestedDayzXyz"] == json!(WANNSEE_PILOT)
            && pilot_model["path"] == STOCK_MODEL,
        "The signed Havel-26 pilot inventory changed"
    );

    let coarse = &plan["coarserStockAlternative"];
    let stock = geometry["features"]
        .as_array()
        .context("Missing Wannsee geometry features")?
        .iter()
        .filter(|feature| feature["properties"]["role"] == "coarser_stock_alternative")
        .collect::<Vec<_>>();
    ensure!(stock.len() == 1, "Missing or ambiguous coarse stock union");
    let corner = [
        ORIGIN[0] + WANNSEE_PILOT[0] - HALF_STOCK_SIDE,
        ORIGIN[1] + WANNSEE_PILOT[2] - HALF_STOCK_SIDE,
    ];
    let layout = stock_layout(&stock[0]["geometry"], corner)?;
    let stock_area = HALF_STOCK_SIDE.powi(2)
        * layout
            .iter()
            .map(|(_, size)| f64::from(size * size))
            .sum::<f64>();
    ensure!(
        coarse["stockCount"] == layout.len() && coarse["stockAreaM2"] == stock_area,
        "Restored stock tile count or area changed"
    );
    let mut placements = String::from("id\tmodel\tx\ty\tz\tyaw\tscale\n");
    for ([x, z], size) in layout {
        let center = [
            corner[0] - ORIGIN[0] + HALF_STOCK_SIDE * (f64::from(x) + f64::from(size) / 2.),
            corner[1] - ORIGIN[1] + HALF_STOCK_SIDE * (f64::from(z) + f64::from(size) / 2.),
        ];
        let [easting, northing] = center;
        let scale = f64::from(size) / 2.;
        let height = WANNSEE_PILOT[1];
        placements.push_str(&format!(
            "wannsee_stock_{x}_{z}\t{STOCK_MODEL}\t{easting}\t{height}\t{northing}\t0\t{scale}\n"
        ));
    }

    let scratch = output.with_extension(format!("wannsee-source-part-{}", std::process::id()));
    ensure!(
        !output.exists() && !output.is_symlink(),
        "Choose a new source output"
    );
    fs::create_dir(&scratch)?;
    let result = (|| {
        fs::create_dir(scratch.join("meshes"))?;
        let mut tiles = Vec::new();
        let mut triangles = 0;
        let mut tile_ids = BTreeSet::new();
        for tile in preview["tiles"]
            .as_array()
            .context("Missing Wannsee surface tiles")?
        {
            let row = tile["row"].as_u64().context("Missing tile row")?;
            let column = tile["column"].as_u64().context("Missing tile column")?;
            let id = format!("berlin_water_{REACH}_{row:04}_{column:04}");
            ensure!(
                tile_ids.insert(id.clone()),
                "Duplicate Wannsee surface tile"
            );
            let [e, n] = pair(&tile["origin"])?;
            let mesh_path = format!("meshes/{id}.json");
            let height = WANNSEE_PILOT[1];
            let mesh_hash = write(
                &scratch.join(&mesh_path),
                &json!({
                    "name": id,
                    "origin": tile["origin"],
                    "stageM": height,
                    "points": tile["points"],
                    "triangles": tile["triangles"],
                }),
            )?;
            let faces = tile["triangles"]
                .as_array()
                .context("Missing tile faces")?
                .len();
            triangles += faces;
            let model = format!("riffy/berlinfull/models/water/{REACH}/{id}.p3d");
            let [x, z] = [e - ORIGIN[0], n - ORIGIN[1]];
            placements.push_str(&format!("{id}\t{model}\t{x}\t{height}\t{z}\t0\t1\n"));
            tiles.push(json!({
                "id": id, "model": model, "dayzXYZ": [x, height, z], "meshPath": mesh_path,
                "meshSha256": mesh_hash, "triangles": faces,
            }));
        }
        ensure!(
            coarse["customMeshes"] == tiles.len() && coarse["customTriangles"] == triangles,
            "Custom surface tile/triangle counts changed"
        );
        fs::write(scratch.join("candidate-placements.tsv"), &placements)?;
        write(
            &scratch.join("surface-manifest.json"),
            &json!({
                "version": 1,
                "world": "berlinfull",
                "crs": CRS,
                "verticalDatum": "DHHN2016",
                "originUtm": ORIGIN,
                "reachName": REACH,
                "authoritativeOutline": plan["officialOutline"],
                "stageMNHN": WANNSEE_PILOT[1],
                "nativeStatus": "source_fixture_only",
                "terrainBedWritten": false,
                "targetEditableWrpSha256": HAVEL_26,
                "sourceSha256": {
                    "wannseeCandidate": plan_sha,
                    "coarsePreview": preview_sha,
                    "geometry": geometry_sha,
                    "signedPilotAudit": pilot_sha,
                    "targetVerifiedWorld": world_proof_sha,
                    "terrainEquivalence": binding_sha,
                },
                "placementCandidate": {
                    "file": "candidate-placements.tsv",
                    "sha256": digest(placements.as_bytes()),
                    "retainedStockPilotObjectId": 33842928,
                    "stockCount": coarse["stockCount"],
                    "stockAreaM2": stock_area,
                    "customCount": tiles.len(),
                    "customAreaM2": coarse["customAreaM2"],
                    "customTriangleCount": triangles,
                    "requiresNativeBinarizeAndWaterAcceptance": true,
                },
                "tiles": tiles,
            }),
        )?;
        fs::rename(&scratch, output)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(&scratch);
    }
    result
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = std::env::args_os().skip(1).map(Into::into).collect();
    let [source, world, pilot_proof, output] = args.as_slice() else {
        bail!("Usage: stage_wannsee_surfaces VERIFIED_PREVIEW HAVEL26_EDITABLE_WORLD SIGNED_PILOT_AUDIT.json NEW_SOURCE_DIRECTORY");
    };
    stage(source, world, pilot_proof, output)
}
