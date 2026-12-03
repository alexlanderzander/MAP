//! Verify the native result of Binarize for the surveyed Potsdamer bridge.
use anyhow::{ensure, Context, Result};
use dayzmake_core::{odol::Odol, p3d::P3D};
use dz_core::model_info::parse_odol_header;
use forest_core::odol;
use serde_json::Value;
use std::{fs, io::Cursor, path::PathBuf};

const GEOMETRY: f32 = 1e13;
const ROADWAY: f32 = 3e15;
const VIEW_GEOMETRY: f32 = 6e15;
const FIRE_GEOMETRY: f32 = 7e15;
const CONCRETE: &str = r"dz\surfaces\data\roadway\concrete_ext.paa";
const TRANSLATION_TOLERANCE: f64 = 0.02;

fn point(value: &Value) -> Result<[f64; 3]> {
    let values = value.as_array().context("Expected a survey coordinate")?;
    ensure!(values.len() == 3, "Expected three coordinates");
    let mut output = [0.; 3];
    for (number, value) in output.iter_mut().zip(values) {
        *number = value
            .as_f64()
            .filter(|v| v.is_finite())
            .context("Nonfinite survey coordinate")?;
    }
    Ok(output)
}

fn height(x: f64, z: f64, [a, b, c]: [[f64; 3]; 3]) -> Option<f64> {
    let det = (b[0] - a[0]) * (c[2] - a[2]) - (c[0] - a[0]) * (b[2] - a[2]);
    let u = ((x - a[0]) * (c[2] - a[2]) - (c[0] - a[0]) * (z - a[2])) / det;
    let v = ((b[0] - a[0]) * (z - a[2]) - (x - a[0]) * (b[2] - a[2])) / det;
    (u >= -0.0002 && v >= -0.0002 && u + v <= 1.0002)
        .then_some(a[1] + u * (b[1] - a[1]) + v * (c[1] - a[1]))
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let [source, model, profile] = args.as_slice() else {
        anyhow::bail!("Usage: verify_survey_odol SOURCE_MLOD NATIVE_ODOL SURVEY_PROFILE_JSON");
    };
    let source = P3D::read(&mut Cursor::new(fs::read(source)?))?;
    let bytes = fs::read(model)?;
    let metadata = Odol::read(&mut Cursor::new(&bytes))?;
    let model_info = parse_odol_header(&bytes).context("Missing native model center")?;
    ensure!(
        metadata.version == 56
            && metadata.property_class == "road"
            && metadata.mass > 0.
            && model_info.center == [0.; 3],
        "Expected a native, grounded, collision-bearing ODOL v56 road asset"
    );
    let native = odol::read(&bytes, |_, r| {
        [GEOMETRY, ROADWAY, VIEW_GEOMETRY, FIRE_GEOMETRY].contains(&r)
    })?;
    for resolution in [GEOMETRY, VIEW_GEOMETRY, FIRE_GEOMETRY] {
        let collision = native
            .iter()
            .find(|lod| lod.resolution == resolution)
            .context("Missing collision LOD")?;
        ensure!(
            collision.faces.len() >= 78 && collision.vertices.len() >= 78,
            "Native collision is unexpectedly empty"
        );
        println!(
            "Collision LOD {resolution:e}: {} vertices / {} faces",
            collision.vertices.len(),
            collision.faces.len()
        );
    }
    let original = source
        .lods
        .iter()
        .find(|lod| lod.resolution == ROADWAY)
        .context("Missing source Roadway")?;
    let original_vertices: Vec<_> = original
        .points
        .iter()
        .map(|p| [p.coords.0, p.coords.1, p.coords.2])
        .collect();
    let deck = native
        .iter()
        .find(|lod| lod.resolution == ROADWAY)
        .context("Missing native Roadway")?;
    ensure!(
        deck.faces.len() == original.faces.len() && deck.faces.len() == 78,
        "Native Roadway lost surveyed faces"
    );
    let coordinate_match = |a: &[f32; 3], b: &[f32; 3]| {
        a.iter()
            .zip(b)
            .all(|(&x, &y)| f64::from((x - y).abs()) < TRANSLATION_TOLERANCE)
    };
    for (before, after) in [
        (&original_vertices, &deck.vertices),
        (&deck.vertices, &original_vertices),
    ] {
        ensure!(
            before
                .iter()
                .all(|v| after.iter().any(|r| coordinate_match(v, r))),
            "Compiled Roadway vertex drift"
        );
    }
    let mut triangles = Vec::new();
    let mut area = 0.;
    for (index, vertices) in deck.faces.iter().enumerate() {
        ensure!(vertices.len() == 3, "Expected surveyed Roadway triangles");
        let texture = deck
            .face_textures
            .get(index)
            .and_then(|i| deck.textures.get(usize::from(*i)));
        ensure!(
            texture.is_some_and(|t| t.eq_ignore_ascii_case(CONCRETE)),
            "Unexpected native deck surface"
        );
        let mut world = [[0.; 3]; 3];
        for (corner, &vertex) in world.iter_mut().zip(vertices) {
            *corner = deck
                .vertices
                .get(usize::from(vertex))
                .context("Invalid Roadway index")?
                .map(f64::from);
        }
        let [a, b, c] = world;
        let up = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]);
        ensure!(up > 0.0001, "Native Roadway does not wind upward");
        area += up * 0.5;
        triangles.push(world);
    }
    let profile: Value = serde_json::from_slice(&fs::read(profile)?)?;
    let [ox, oy, oz] = point(&profile["dayzOrigin"])?;
    let surveyed_area = profile["footprintAreaM2"]
        .as_f64()
        .context("Missing cadastral area")?;
    ensure!(
        (area - surveyed_area).abs() <= 0.010,
        "Native Roadway area differs from survey: {area}"
    );
    let mut check = Vec::new();
    for id in ["3446063A1", "3446063A2"] {
        let controls = profile["carriageways"][id]["dayzProbes"]
            .as_array()
            .context("Missing route controls")?;
        ensure!(controls.len() == 5, "Expected five route controls");
        check.extend(controls);
    }
    let width = profile["fullWidthProbes"]
        .as_array()
        .context("Missing full-width controls")?;
    for row in width {
        check.extend([&row["west"], &row["east"]]);
    }
    ensure!(check.len() == 16, "Expected sixteen bridge controls");
    for item in check {
        let [x, y, z] = point(item)?;
        let measured = triangles
            .iter()
            .find_map(|&candidate| height(x - ox, z - oz, candidate))
            .context("No native Roadway at survey control")?
            + oy;
        ensure!(
            (measured - y).abs() <= TRANSLATION_TOLERANCE,
            "Roadway Y{measured} vs expected {y} at X{x} Z{z}"
        );
    }
    println!(
        "ODOL v56, center {:?}, native mass {:.1}",
        model_info.center, metadata.mass
    );
    println!(
        "All {} Roadway triangles wind upwards with native concrete. Plan area {area:.3} m².",
        triangles.len()
    );
    println!("All 16 reference crossing heights match within {TRANSLATION_TOLERANCE} m.");
    Ok(())
}
