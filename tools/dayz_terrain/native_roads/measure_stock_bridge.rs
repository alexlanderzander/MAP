//! Place one installed structural bridge over the mapped Landwehrkanal span.

use anyhow::{Context, Result, ensure};
use dayz_road_tool::{
    geometry::{Point, add, mul, norm, rotate, sub},
    odol,
    rails::BridgeKit,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    path::{Path, PathBuf},
};

const ROADWAY: f32 = 3e15;
const GEOMETRY: f32 = 1e13;
const LANDWEHRKANAL: &str = "4492320";
const POTSDAMER_BRUECKE: &str = "16943611";

fn point(value: &Value) -> Result<Point> {
    Ok([
        value[0].as_f64().context("Missing X")?,
        value[1].as_f64().context("Missing Z")?,
    ])
}

fn write(path: &Path, value: &Value) -> Result<()> {
    fs::write(path, serde_json::to_string_pretty(value)? + "\n")?;
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let [profile, waters, model, out] = args.as_slice() else {
        anyhow::bail!(
            "Usage: measure_stock_bridge CROSSINGS_JSON ROAD_WATER_INVENTORY_JSON BRIDGE_STONE_25_P3D OUT_DIR"
        )
    };
    let profile: Value = serde_json::from_slice(&fs::read(profile)?)?;
    let waters: Value = serde_json::from_slice(&fs::read(waters)?)?;
    ensure!(
        profile["world"] == "berlinfull"
            && waters["world"] == "berlinfull"
            && profile["sourceOsmSha256"] == waters["sourceOsmSha256"],
        "Water and crossing sources differ"
    );
    let crossing = profile["crossings"]
        .as_array()
        .context("Missing road profile")?
        .iter()
        .find(|row| row["osmWayId"] == POTSDAMER_BRUECKE)
        .context("Potsdamer Brücke is missing")?;
    let overlays = waters["driveRouteCriticalCrossings"]
        .as_array()
        .context("Missing road waters")?
        .iter()
        .find(|row| row["osmWayId"] == POTSDAMER_BRUECKE)
        .context("Potsdamer Brücke water geometry is missing")?;
    let axis = overlays["water"]
        .as_array()
        .context("Missing water evidence")?
        .iter()
        .find(|row| row["osmId"] == LANDWEHRKANAL)
        .context("Missing Landwehrkanal centerline")?;
    let mapped_water_width = overlays["water"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|row| row["layer"] == "area")
        .filter_map(|row| row["inWaterCenterlineMeters"].as_f64())
        .sum::<f64>();
    let p = crossing["centerline"]
        .as_array()
        .context("Missing bridge source centerline")?;
    let d = sub(
        point(p.last().context("Missing end of bridge")?)?,
        point(&p[0])?,
    );
    let heading = d[1].atan2(d[0]);
    let forward = mul(d, 1. / norm(d));
    let sideways = [forward[1], -forward[0]];

    let model_path = r"dz\structures\roads\bridges\bridge_stone_25.p3d";
    ensure!(
        model
            .file_name()
            .and_then(|name| name.to_str())
            .is_some_and(|name| name.eq_ignore_ascii_case("bridge_stone_25.p3d")),
        "Expected the installed Bridge_Stone_25.p3d"
    );
    let bytes = fs::read(model)?;
    let info = dz_core::model_info::parse_odol_header(&bytes).context("No ODOL center")?;
    let kit = BridgeKit::open(model)?;
    ensure!(
        kit.length() > mapped_water_width + 2. && mapped_water_width > 0.,
        "Stone bridge is too short for the observed water"
    );
    let lods = odol::read(&bytes, |_, resolution| {
        resolution == GEOMETRY || resolution == ROADWAY || resolution == odol::MEMORY
    })?;
    let geometry = lods
        .iter()
        .find(|lod| lod.resolution == GEOMETRY)
        .context("Missing physical Geometry LOD")?;
    let roadway = lods
        .iter()
        .find(|lod| lod.resolution == ROADWAY)
        .context("Missing Roadway LOD")?;
    ensure!(
        !geometry.faces.is_empty() && !roadway.faces.is_empty(),
        "Model must have deck support and structural collision"
    );
    let deck_height = roadway
        .vertices
        .iter()
        .map(|v| f64::from(v[1]))
        .fold(f64::NEG_INFINITY, f64::max);
    ensure!(
        (deck_height - kit.deck).abs() < 0.10,
        "Memory port and actual Roadway height differ"
    );

    // The pilot road elevation follows existing dry approach terrain. Confirm both landings with
    // native Roadway and repeat after opening the canal bed. It is not a survey of bridge height.
    let center = point(&axis["intersectionDayz"])?;
    let start = sub(center, mul(forward, kit.length() * 0.5));
    let (pieces, end) = kit.lay(start, heading, 1);
    let placed = &pieces[0];
    let deck_world_y = 37.18;
    let y = deck_world_y - deck_height;
    let [x, z] = placed.position;
    let yaw = placed.rotation.rem_euclid(360.);
    let [cx, cy, cz] = info.center.map(f64::from);
    let roadway_world = roadway
        .vertices
        .iter()
        .map(|v| {
            let [vx, vz] = add(
                [x, z],
                rotate([f64::from(v[0]), f64::from(v[2])], -yaw.to_radians()),
            );
            [vx, y + f64::from(v[1]), vz]
        })
        .collect::<Vec<_>>();
    let mut routes = Vec::new();
    for (name, offset) in [("center", 0.), ("left_wheel", -1.2), ("right_wheel", 1.2)] {
        let track = [
            add(add(start, mul(forward, 0.2)), mul(sideways, offset)),
            add(sub(end, mul(forward, 0.2)), mul(sideways, offset)),
        ];
        routes.push(
            json!({"id":format!("potsdamer_bridge_{name}"),"label":"Potsdamer Brücke",
            "mode":"drive","expectation":"native_roadway","dayzPoints":track}),
        );
    }
    let approaches = [
        sub(start, mul(forward, 7.)),
        start,
        end,
        add(end, mul(forward, 7.)),
    ];
    routes.push(
        json!({"id":"potsdamer_bridge_approaches","label":"Zufahrten Potsdamer Brücke",
        "mode":"drive","expectation":"source_only","dayzPoints":approaches}),
    );
    let native = json!({"Objects":[{"name":model_path,"pos":[x - cx,y - cy,z - cz],"ypr":[yaw.to_radians(),0.,0.],"scale":1.0}]});
    let proof = json!({"world":"berlinfull","status":"native_bridge_and_open_channel_verification_pending",
        "osmWayId":POTSDAMER_BRUECKE,"waterCenterlineOsmWayId":LANDWEHRKANAL,"sourceOsmSha256":profile["sourceOsmSha256"],
        "model":model_path,"modelSha256":format!("{:x}", Sha256::digest(&bytes)), "odolBoundingCenter":info.center,
        "geometryVertices":geometry.vertices.len(),"geometryFaces":geometry.faces.len(),"roadwayFaces":roadway.faces,
        "roadwayVertices":roadway_world,"sourceBridgeLengthMeters":crossing["lengthMeters"],"stockSpanMeters":kit.length(),
        "mappedWaterCenterlineMeters":mapped_water_width,"dayzOrigin":[x,y,z],"deckStartDayz":start,"deckEndDayz":end,
        "headingDegrees":yaw,"deckYTarget":deck_world_y,"localRoadwayTopY":deck_height,
        "structuralDepthMeters":kit.pier,
        "clearanceStatus":"current_base_terrain_filled_through_water_crossing_native_open_bed_required",
        "runtimeTransformStatus":"radians_and_unrotated_odol_center_inferred_from_verified_asf3_12",
        "attribution":"© OpenStreetMap contributors, ODbL 1.0"});
    fs::create_dir(out)?;
    write(&out.join("bridge.json"), &proof)?;
    write(
        &out.join("traversal.json"),
        &json!({"world":"berlinfull","routes":routes}),
    )?;
    write(&out.join("berlin_potsdamer_bridge_runtime.json"), &native)?;
    fs::write(
        out.join("template-names.csv"),
        format!("template,work_drive_model\npotsdamer_bridge_pilot,P:\\{model_path}\n"),
    )?;
    fs::write(
        out.join("objects-bridge.txt"),
        format!(
            "\"potsdamer_bridge_pilot\";{:.6};{z:.6};{yaw:.6};0;0;1;{y:.6}\n",
            x + 200_000.
        ),
    )?;
    println!(
        "Potsdamer Brücke: measured {:.3} m proxy over {:.2} m mapped water. Actual open-bed bridge test pending.",
        kit.length(),
        mapped_water_width
    );
    Ok(())
}
