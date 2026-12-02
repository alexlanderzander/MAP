//! Turn one dry part of the Berlin source route into connected DayZ road models.

use anyhow::{Context, Result, ensure};
use dayz_road_tool::{
    document::RoutingSettings,
    geometry::{Point, add, mul, norm, rotate, sub},
    odol, rails,
    roads::{self, CatalogPart, PlacedPart},
    routing::{blocked_segment, inside},
    shapefile, terrain,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    env,
    fmt::Write,
    fs,
    path::{Path, PathBuf},
    sync::atomic::AtomicBool,
};

const TB_ORIGIN: Point = [200_000., 0.];
const ROAD_LIFT: f64 = 0.08;
const MAX_GRADE: f64 = 0.10;
const ROADWAY: f32 = 3e15;
const TOLERANCE: f64 = 3.0;

fn point(value: &Value) -> Result<Point> {
    let values = value.as_array().context("Expected two road coordinates")?;
    ensure!(values.len() == 2, "Expected two road coordinates");
    let x = values[0].as_f64().context("Invalid road x")?;
    let z = values[1].as_f64().context("Invalid road z")?;
    ensure!(
        (0. ..49_152.).contains(&x) && (0. ..49_152.).contains(&z),
        "Road leaves BerlinFull"
    );
    Ok(add([x, z], TB_ORIGIN))
}

type Bounds = [Point; 2];

fn bounds(points: &[Point]) -> Bounds {
    points.iter().fold(
        [[f64::INFINITY; 2], [f64::NEG_INFINITY; 2]],
        |[low, high], p| {
            [
                [low[0].min(p[0]), low[1].min(p[1])],
                [high[0].max(p[0]), high[1].max(p[1])],
            ]
        },
    )
}

fn overlaps([a, b]: Bounds, [c, d]: Bounds) -> bool {
    a[0] <= d[0] && c[0] <= b[0] && a[1] <= d[1] && c[1] <= b[1]
}

fn border(a: Point, b: Point, half_width: f64) -> [Point; 4] {
    let delta = sub(b, a);
    let normal = mul([delta[1], -delta[0]], half_width / norm(delta));
    [
        add(a, normal),
        add(b, normal),
        sub(b, normal),
        sub(a, normal),
    ]
}

struct WaterGeometry {
    outline: Vec<Point>,
    bounds: Bounds,
}

fn clear(outline: &[Point], water: &[WaterGeometry]) -> bool {
    let limits = bounds(outline);
    !water
        .iter()
        .filter(|body| overlaps(limits, body.bounds))
        .any(|body| {
            inside(body.outline[0], outline)
                || outline
                    .iter()
                    .copied()
                    .zip(outline.iter().copied().cycle().skip(1))
                    .take(outline.len())
                    .any(|(a, b)| blocked_segment(a, b, std::slice::from_ref(&body.outline)))
        })
}

fn allowed(
    a: Point,
    b: Point,
    ground: &dyn Fn(Point) -> Option<f64>,
    water: &[WaterGeometry],
) -> bool {
    blocker(a, b, ground, water).is_none()
}

fn blocker(
    a: Point,
    b: Point,
    ground: &dyn Fn(Point) -> Option<f64>,
    water: &[WaterGeometry],
) -> Option<&'static str> {
    let delta = sub(b, a);
    let length = norm(delta);
    if length <= 0.001 {
        return Some("coincident_source_points");
    }
    let checks = (length / 4.).ceil() as usize;
    if !clear(&border(a, b, 4.), water) {
        return Some("mapped_water_at_road_footprint");
    }
    for i in 0..checks {
        let start = add(a, mul(delta, i as f64 / checks as f64));
        let end = add(a, mul(delta, (i + 1) as f64 / checks as f64));
        let (Some(left), Some(right)) = (ground(start), ground(end)) else {
            return Some("missing_ground_height");
        };
        if (right - left).abs() > MAX_GRADE * length / checks as f64 {
            return Some("source_grade_above_ten_percent");
        }
    }
    None
}

fn route_sections(
    points: &[Point],
    source: &Value,
    ground: &dyn Fn(Point) -> Option<f64>,
    water: &[WaterGeometry],
) -> Result<Vec<(usize, usize, Option<String>)>> {
    let mut reasons = vec![None; points.len() - 1];
    for crossing in source["criticalCrossings"]
        .as_array()
        .context("Missing road separations")?
    {
        let start = crossing["startIndex"]
            .as_u64()
            .context("Missing crossing start")? as usize;
        let end = crossing["endIndex"]
            .as_u64()
            .context("Missing crossing end")? as usize;
        ensure!(
            start < end && end < points.len(),
            "Crossing leaves Berlin route"
        );
        let kind = crossing["reason"]
            .as_str()
            .context("Missing crossing type")?;
        reasons[start..end].fill(Some(format!("tagged_{kind}")));
    }
    for (i, pair) in points.windows(2).enumerate() {
        if reasons[i].is_none() {
            reasons[i] = blocker(pair[0], pair[1], ground, water).map(str::to_owned);
        }
    }
    let mut out = Vec::new();
    for (i, reason) in reasons.into_iter().enumerate() {
        if let Some((_, end, previous_reason)) =
            out.last_mut().filter(|(_, _, last)| *last == reason)
        {
            *end += 1;
            debug_assert_eq!(*previous_reason, reason);
        } else {
            out.push((i, i + 1, reason));
        }
    }
    Ok(out)
}

fn distance(points: &[Point]) -> f64 {
    points.windows(2).map(|p| norm(sub(p[1], p[0]))).sum()
}

fn fit_bounded(
    points: &[Point],
    sections: &[(usize, usize)],
    settings: &RoutingSettings,
    catalog: &[CatalogPart],
    allowed: impl Fn(Point, Point) -> bool + Copy,
) -> Result<(usize, usize, Vec<PlacedPart>)> {
    let mut candidates = Vec::new();
    for &(first, last) in sections {
        let mut start = first;
        while start < last {
            let mut end = start + 1;
            while end < last && distance(&points[start..=end]) < 260.0 {
                end += 1;
            }
            let length = distance(&points[start..=end]);
            if (100. ..=350.).contains(&length) {
                candidates.push((start, end, length));
            }
            start = end;
        }
    }
    candidates.sort_by(|a, b| b.2.total_cmp(&a.2));
    for (start, end, _) in candidates.into_iter().take(40) {
        if let Ok(parts) = roads::fit(&points[start..=end], "asf3", catalog, settings, allowed) {
            return Ok((start, end, parts));
        }
    }
    anyhow::bail!(
        "No 100–350 m dry route stretch can be connected with the measured stock asphalt parts"
    )
}

fn offset_lane(points: &[Point], offset: f64) -> Vec<Point> {
    points
        .iter()
        .enumerate()
        .map(|(i, point)| {
            let before = points[i.saturating_sub(1)];
            let after = points[(i + 1).min(points.len() - 1)];
            let tangent = sub(after, before);
            add(
                *point,
                mul([tangent[1], -tangent[0]], offset / norm(tangent)),
            )
        })
        .collect()
}

fn route_probes(points: &[Point]) -> Value {
    let mut routes = Vec::new();
    for (name, offset) in [("center", 0.), ("left_wheel", -1.2), ("right_wheel", 1.2)] {
        routes.push(
            json!({"id":format!("stock_corridor_{name}"),"label":"Wannsee–Mitte road parts",
            "mode":"drive","expectation":"native_roadway","roadwayType":"concrete_ext",
            "dayzPoints":offset_lane(points, offset)}),
        );
    }
    let straight_control = if points.len() >= 5 {
        &points[2..5]
    } else {
        points
    };
    for (name, offset) in [("left_outside", -6.), ("right_outside", 6.)] {
        routes.push(
            json!({"id":format!("stock_corridor_{name}"),"label":"Beside stock corridor",
            "mode":"drive","expectation":"outside_roadway","roadwayType":"concrete_ext",
            "dayzPoints":offset_lane(straight_control, offset)}),
        );
    }
    json!({"world":"berlinfull","routes":routes})
}

fn export(
    out: &Path,
    source: &Value,
    points: &[Point],
    start: usize,
    end: usize,
    parts: &[PlacedPart],
    catalog: &[CatalogPart],
    models: &Path,
    ground: &dyn Fn(Point) -> Option<f64>,
    water: &[WaterGeometry],
) -> Result<()> {
    let poses = rails::lay_on_terrain(parts, &[], &[], catalog, &|p| {
        ground(p).map(|height| height + ROAD_LIFT)
    })?;
    let mut templates = BTreeMap::new();
    let mut objects = String::new();
    let mut measurements = Vec::new();
    let mut runtime = Vec::new();
    for (part, pose) in parts.iter().zip(&poses) {
        let name = Path::new(&part.model)
            .file_stem()
            .context("Missing stock model name")?
            .to_string_lossy();
        let template = name.replace(' ', "_");
        let (yaw, pitch, roll) = pose.angles();
        let [x, z, y] = pose.origin;
        writeln!(
            objects,
            "\"{template}\";{x:.6};{z:.6};{yaw:.6};{pitch:.6};{roll:.6};1;{y:.6}"
        )?;
        let model_path = format!(
            r"dz\structures\roads\parts\{}",
            part.model.to_ascii_lowercase()
        );
        templates.insert(template, model_path.clone());
        let model = catalog
            .iter()
            .find(|item| item.path == part.model)
            .context("Fitted road outside catalog")?;
        let local = |p: Point| {
            let local = rotate(sub(p, part.position), part.rotation.to_radians());
            pose.apply([local[0] as f32, 0., local[1] as f32])
        };
        let waypoints = roads::centerline(std::slice::from_ref(part), catalog)
            .into_iter()
            .map(local)
            .collect::<Vec<_>>();
        let bytes = fs::read(models.join(&part.model))?;
        let info = dz_core::model_info::parse_odol_header(&bytes)
            .context("Fitted road has no ODOL bounding center")?;
        let lods = odol::read(&bytes, |_, r| {
            r == ROADWAY || r == odol::MEMORY || r == 1e13
        })?;
        let roadway = lods
            .iter()
            .find(|l| l.resolution == ROADWAY)
            .context("Fitted road has no Roadway LOD")?;
        ensure!(
            !roadway.faces.is_empty(),
            "Fitted road has no support faces"
        );
        let footprint = roadway
            .vertices
            .iter()
            .map(|&v| pose.apply(v))
            .collect::<Vec<_>>();
        for face in &roadway.faces {
            let outline = face
                .iter()
                .map(|&i| [footprint[i as usize][0], footprint[i as usize][1]])
                .collect::<Vec<_>>();
            ensure!(
                clear(&outline, water),
                "A fitted Roadway face intersects source water"
            );
        }
        let [cx, cy, cz] = info.center.map(f64::from);
        let intended = [x - TB_ORIGIN[0], y, z];
        let yaw_pitch_roll = [yaw, pitch, roll];
        runtime.push(
            json!({"name":model_path, "pos":[intended[0] - cx, intended[1] - cy, intended[2] - cz],
            "ypr":yaw_pitch_roll.map(f64::to_radians), "scale":1.0}),
        );
        let memory = lods
            .iter()
            .find(|l| l.resolution == odol::MEMORY)
            .context("Fitted road has no Memory LOD")?;
        let ports = ["lb", "pb", "le", "pe"].map(|name| (name, memory.point(name)));
        let [a, b] = [
            model.model.ports[0].context("Missing entry port")?,
            model.model.ports[1].context("Missing exit port")?,
        ];
        let dot = -a.outward[0] * b.outward[0] - a.outward[1] * b.outward[1];
        let bend = dot.clamp(-1., 1.).acos().to_degrees();
        measurements.push(json!({"model": model_path, "nominalPartMeters": model.model.length,
            "centerline": waypoints.iter().map(|p| [p[0] - TB_ORIGIN[0], p[2], p[1]]).collect::<Vec<_>>(),
            "roadwayVertices": footprint.iter().map(|p| [p[0] - TB_ORIGIN[0], p[2], p[1]]).collect::<Vec<_>>(),
            "roadwayFaces": roadway.faces, "originDayz": intended, "yawPitchRollDegrees": yaw_pitch_roll,
            "modelSha256": format!("{:x}", Sha256::digest(&bytes)), "odolBoundingCenter": info.center,
            "memoryPoints": ports.into_iter().collect::<BTreeMap<_,_>>(), "turnDegrees": bend,
            "roadwayTextures": roadway.textures, "geometryVertices": lods.iter().find(|l| l.resolution == 1e13).map(|l| l.vertices.len())}));
    }
    let (mut centerline, mut seam_distance) = (Vec::<Point>::new(), 0.0_f64);
    for pair in measurements.windows(2) {
        let from = pair[0]["centerline"]
            .as_array()
            .and_then(|points| points.last())
            .context("Missing seam exit")?;
        let to = pair[1]["centerline"].get(0).context("Missing seam entry")?;
        let error = (0..3)
            .map(|axis| (from[axis].as_f64().unwrap() - to[axis].as_f64().unwrap()).powi(2))
            .sum::<f64>()
            .sqrt();
        seam_distance = seam_distance.max(error);
    }
    ensure!(
        seam_distance < 0.01,
        "The road parts do not join in three dimensions"
    );
    for part in &measurements {
        for point in part["centerline"].as_array().unwrap() {
            let next = [point[0].as_f64().unwrap(), point[2].as_f64().unwrap()];
            if centerline
                .last()
                .is_none_or(|last| norm(sub(next, *last)) > 0.001)
            {
                centerline.push(next);
            }
        }
    }
    let template_rows = templates
        .into_iter()
        .map(|(name, model)| format!("{name},P:\\{model}\n"))
        .collect::<String>();
    let plan = route_probes(&centerline);
    let mut bends = measurements.iter().enumerate().filter(|(_,part)| part["turnDegrees"].as_f64().unwrap() > 0.01)
        .map(|(index, part)| json!({"partIndex":index,"degrees":part["turnDegrees"],"dayzOrigin":part["originDayz"],"model":part["model"]}))
        .collect::<Vec<_>>();
    bends.sort_by(|a, b| {
        b["degrees"]
            .as_f64()
            .unwrap()
            .total_cmp(&a["degrees"].as_f64().unwrap())
    });
    let proof = json!({"world":"berlinfull", "sourceRouteId":source["id"], "sourceNodeStart":start, "sourceNodeEnd":end,
        "sourceMeters":distance(&points[start..=end]), "maxConnectorErrorMeters":seam_distance,
        "status":"native_roadway_and_traversal_pending","taggedStructuresExcluded":true, "maxSourceGrade":MAX_GRADE,
        "modelCount":parts.len(), "absoluteAltitude":true, "attribution":"© OpenStreetMap contributors, ODbL 1.0",
        "measurements":measurements, "bendsDescending":bends,
        "runtimeTransformStatus":"radians_and_unrotated_odol_center_inferred_from_verified_asf3_12",
        "absolutePlacementsForTerrainBuilder":true});
    fs::create_dir(out)?;
    fs::write(out.join("objects-road.txt"), objects)?;
    fs::write(
        out.join("template-names.csv"),
        format!("template,work_drive_model\n{template_rows}"),
    )?;
    fs::write(
        out.join("traversal.json"),
        serde_json::to_string_pretty(&plan)? + "\n",
    )?;
    fs::write(
        out.join("berlin_stock_corridor_runtime.json"),
        serde_json::to_string_pretty(&json!({"Objects":runtime}))? + "\n",
    )?;
    fs::write(
        out.join("fit.json"),
        serde_json::to_string_pretty(&proof)? + "\n",
    )?;
    println!(
        "{} measured stock road objects on {:.1} source metres. Max 3D seam error {:.6} m.",
        parts.len(),
        distance(&points[start..=end]),
        seam_distance
    );
    Ok(())
}

fn expansion_chunks(
    points: &[Point],
    source: &[(usize, usize, Option<String>)],
) -> Vec<(usize, usize, Option<String>)> {
    let mut chunks = Vec::new();
    for (first, last, reason) in source {
        if reason.is_some() {
            chunks.push((*first, *last, reason.clone()));
            continue;
        }
        let mut start = *first;
        while start < *last {
            let mut end = start + 1;
            while end < *last && distance(&points[start..=end + 1]) <= 320. {
                end += 1;
            }
            chunks.push((start, end, None));
            start = end;
        }
    }
    chunks
}

fn expand(
    out: &Path,
    route: &Value,
    points: &[Point],
    sections: &[(usize, usize, Option<String>)],
    settings: &RoutingSettings,
    catalog: &[CatalogPart],
    models: &Path,
    ground: &dyn Fn(Point) -> Option<f64>,
    water: &[WaterGeometry],
) -> Result<()> {
    fs::create_dir(out)?;
    let mut intervals = Vec::new();
    let mut meters_by_status = BTreeMap::<String, f64>::new();
    let mut fitted_pieces = 0;
    for (start, end, reason) in expansion_chunks(points, sections) {
        let path = &points[start..=end];
        let meters = distance(path);
        let mut folder = None;
        let mut error = None;
        let state = match reason.as_deref() {
            Some(blocked) => blocked,
            None if meters < 24. => "too_short_for_stock_fit",
            None if meters > 350. => "single_source_edge_exceeds_fit_window",
            None => {
                let fit = roads::fit(path, "asf3", catalog, settings, |a, b| {
                    allowed(a, b, ground, water)
                });
                match fit.and_then(|parts| {
                    let name = format!("nodes_{start:04}_{end:04}");
                    export(
                        &out.join(&name),
                        route,
                        points,
                        start,
                        end,
                        &parts,
                        catalog,
                        models,
                        ground,
                        water,
                    )?;
                    Ok((name, parts.len()))
                }) {
                    Ok((name, count)) => {
                        folder = Some(name);
                        fitted_pieces += count;
                        "fitted_run_native_and_end_joins_pending"
                    }
                    Err(cause) => {
                        error = Some(cause.to_string());
                        "stock_fit_failed_unsmoothed_source_retained"
                    }
                }
            }
        };
        *meters_by_status.entry(state.to_owned()).or_default() += meters;
        let endpoints = [sub(points[start], TB_ORIGIN), sub(points[end], TB_ORIGIN)];
        intervals.push(json!({"sourceStartIndex":start, "sourceEndIndex":end, "lengthMeters":meters,
            "dayzEndpoints":endpoints, "status":state, "placementDirectory":folder, "fitError":error}));
    }
    let proof = json!({"world":"berlinfull", "sourceRouteId":route["id"], "sourceMeters":distance(points),
        "metersByStatus":meters_by_status, "sourceIntervals":intervals, "fittedPieces":fitted_pieces,
        "status":"source_fit_inventory_no_claim_of_end_to_end_continuity",
        "sourceGradeLimit":MAX_GRADE, "gradeSeparationRequiresNativeGeometry":true});
    fs::write(
        out.join("route-coverage.json"),
        serde_json::to_string_pretty(&proof)? + "\n",
    )?;
    println!(
        "Fit expansion: {fitted_pieces} models on {:.1} source metres. See route-coverage.json.",
        meters_by_status
            .get("fitted_run_native_and_end_joins_pending")
            .copied()
            .unwrap_or_default()
    );
    Ok(())
}

fn main() -> Result<()> {
    let mut args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    let full = args
        .first()
        .is_some_and(|path| path.as_os_str() == "--expand");
    if full {
        args.remove(0);
    }
    ensure!(
        args.len() == 7,
        "Usage: fit_stock_corridor [--expand] ROUTE_JSON TERRAIN_ASC WATER_AREAS_SHP WATER_LINES_SHP STOCK_PARTS_DIR TERRAIN_CACHE OUT_DIR"
    );
    let (route, asc, water_areas, water_lines, models, cache, out) = (
        &args[0], &args[1], &args[2], &args[3], &args[4], &args[5], &args[6],
    );
    let plan: Value = serde_json::from_slice(&fs::read(route)?)?;
    ensure!(
        plan["world"] == "berlinfull" && plan["route"]["mode"] == "drive",
        "Expected a BerlinFull driving route"
    );
    let route = &plan["route"];
    let points = route["dayzPoints"]
        .as_array()
        .context("Missing road coordinates")?
        .iter()
        .map(point)
        .collect::<Result<Vec<_>>>()?;
    ensure!(
        points.len() > 2,
        "Connected route must contain at least three points"
    );
    let cancel = AtomicBool::new(false);
    ensure!(
        !cache.exists() && !out.exists(),
        "Use new scratch cache and output directories"
    );
    let terrain = terrain::import(asc, cache, &cancel)?;
    ensure!(
        terrain.meta.cols == 4096
            && terrain.meta.rows == 4096
            && terrain.meta.cell == 12.
            && [terrain.meta.east, terrain.meta.north] == TB_ORIGIN,
        "Terrain frame differs from BerlinFull"
    );
    let ground = |point| terrain.sample(point);
    let areas = shapefile::read_water(water_areas, [0., 0.], &cancel)?.areas;
    let lines = shapefile::read_water(water_lines, [0., 0.], &cancel)?.lines;
    let buffered = lines
        .iter()
        .flat_map(|line| line.windows(2))
        .filter(|pair| norm(sub(pair[1], pair[0])) > 0.001)
        .map(|p| border(p[0], p[1], 1.5).to_vec());
    let [low, high] = bounds(&points);
    let route_limits = [sub(low, [20.; 2]), add(high, [20.; 2])];
    let water: Vec<_> = areas
        .into_iter()
        .chain(buffered)
        .map(|outline| WaterGeometry {
            bounds: bounds(&outline),
            outline,
        })
        .filter(|body| overlaps(route_limits, body.bounds))
        .collect();
    let catalog = dz_core::r#gen::road_catalog(models)?;
    let sections = route_sections(&points, route, &ground, &water)?;
    let settings = RoutingSettings {
        tolerance: TOLERANCE,
        min_radius: 25.,
        ..RoutingSettings::default()
    };
    if full {
        return expand(
            out, route, &points, &sections, &settings, &catalog, models, &ground, &water,
        );
    }
    let available = sections
        .iter()
        .filter_map(|(start, end, reason)| reason.is_none().then_some((*start, *end)))
        .collect::<Vec<_>>();
    let (start, end, parts) = fit_bounded(&points, &available, &settings, &catalog, |a, b| {
        allowed(a, b, &ground, &water)
    })?;
    export(
        out, route, &points, start, end, &parts, &catalog, models, &ground, &water,
    )
}
