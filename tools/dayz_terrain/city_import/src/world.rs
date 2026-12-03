use crate::{file_in, read_json, WORLD_SIZE};
use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs::{self, File, OpenOptions};
use std::io::{BufWriter, Read, Write};
use std::path::Path;

mod physical;

const GRID: usize = 4096;
const CELL: f64 = 12.0;
const TERRAIN_OFFSET: usize = 24;
const MATERIAL_OFFSET: usize = TERRAIN_OFFSET + 4 * GRID * GRID + 2 * 1024 * 1024;
const OBJECT_BYTES: usize = 60;
pub const PLACEMENT_TSV_HEADER: [&str; 10] = [
    "id", "model", "x", "y", "z", "yaw", "scale", "height", "pitch", "roll",
];

fn word(data: &[u8], offset: usize) -> Result<u32> {
    Ok(u32::from_le_bytes(
        data.get(offset..offset + 4)
            .context("Truncated WRP or model")?
            .try_into()?,
    ))
}

pub fn float(data: &[u8], offset: usize) -> Result<f32> {
    Ok(f32::from_bits(word(data, offset)?))
}

fn triangle_height(u: f64, v: f64, [sw, se, nw, ne]: [f64; 4]) -> f64 {
    if u + v <= 1.0 {
        sw + (se - sw) * u + (nw - sw) * v
    } else {
        ne + (nw - ne) * (1.0 - u) + (se - ne) * (1.0 - v)
    }
}

pub struct Terrain(Vec<u8>);

impl Terrain {
    pub fn read(path: &Path) -> Result<Self> {
        let data = fs::read(path)?;
        ensure!(
            data.starts_with(b"1WZD")
                && word(&data, 4)? == 1024
                && word(&data, 8)? == 1024
                && word(&data, 12)? == GRID as u32
                && word(&data, 16)? == GRID as u32
                && float(&data, 20)? == 48.0,
            "Expected the corrected BerlinFull 1WZD source"
        );
        Ok(Self(data))
    }

    pub fn sha256(&self) -> String {
        format!("{:x}", Sha256::digest(&self.0))
    }

    fn object_offset(&self) -> Result<usize> {
        let data = &self.0;
        let amount = word(data, MATERIAL_OFFSET)?;
        ensure!(
            (2..=65_536).contains(&amount) && word(data, MATERIAL_OFFSET + 4)? == 0,
            "Invalid WRP material table"
        );
        let mut offset = MATERIAL_OFFSET + 8;
        for _ in 1..amount {
            let length = word(data, offset)? as usize;
            ensure!(
                (1..1024).contains(&length) && word(data, offset + 4 + length)? == 0,
                "Invalid WRP material record"
            );
            offset += 8 + length;
        }
        Ok(offset)
    }

    pub fn ground(&self, x: f64, z: f64) -> Result<f64> {
        let x = (x / CELL).clamp(0.0, (GRID - 1) as f64);
        let z = (z / CELL).clamp(0.0, (GRID - 1) as f64);
        let c = (x as usize).min(GRID - 2);
        let r = (z as usize).min(GRID - 2);
        let (u, v) = (x - c as f64, z - r as f64);
        let position = TERRAIN_OFFSET + 4 * (r * GRID + c);
        let at = |offset| float(&self.0, offset).map(f64::from);
        Ok(triangle_height(
            u,
            v,
            [
                at(position)?,
                at(position + 4)?,
                at(position + GRID * 4)?,
                at(position + GRID * 4 + 4)?,
            ],
        ))
    }

    pub fn placements(&self, mut visit: impl FnMut(u32, &str, &[u8]) -> Result<()>) -> Result<()> {
        let mut offset = self.object_offset()?;
        loop {
            let length = word(&self.0, offset + 52)? as usize;
            if length == 0 {
                ensure!(
                    offset + 56 == self.0.len(),
                    "Unexpected data after WRP terminator"
                );
                return Ok(());
            }
            ensure!(length < 1024, "Invalid source object name length");
            let end = offset + OBJECT_BYTES + length;
            let raw = self
                .0
                .get(offset..end)
                .context("Truncated source WRP object")?;
            visit(
                word(raw, 48)?,
                std::str::from_utf8(&raw[OBJECT_BYTES..])?,
                raw,
            )?;
            offset = end;
        }
    }
}

#[derive(Deserialize)]
struct Plan {
    version: u8,
    #[serde(default)]
    remove_ids: Vec<u32>,
    placements: Vec<String>,
    source_wrp_sha256: Option<String>,
}

#[derive(Deserialize, serde::Serialize)]
pub struct Placement {
    pub id: String,
    pub model: String,
    pub x: f64,
    pub y: f64,
    pub z: f64,
    pub yaw: f64,
    pub scale: f64,
    pub height: Option<f64>,
    #[serde(default)]
    pub pitch: f64,
    #[serde(default)]
    pub roll: f64,
}

pub struct Bounds3d {
    pub(crate) center: [f64; 3],
    height: f64,
    pub corners: [[f64; 2]; 4],
}

pub fn model_path(root: &Path, path: &str) -> Result<std::path::PathBuf> {
    let relative = path.replace('\\', "/");
    ensure!(
        path == path.to_ascii_lowercase()
            && relative.ends_with(".p3d")
            && relative.split('/').all(|segment| {
                !segment.is_empty()
                    && segment.trim() == segment
                    && !matches!(segment, "." | "..")
                    && segment
                        .bytes()
                        .all(|ch| ch.is_ascii_alphanumeric() || b" _.-".contains(&ch))
            }),
        "Unsafe or noncanonical P3D path {path}"
    );
    file_in(root, &relative)
}

pub fn model_info(root: &Path, path: &str) -> Result<Bounds3d> {
    let path = model_path(root, path)?;
    let mut header = Vec::new();
    File::open(&path)
        .with_context(|| path.display().to_string())?
        .take(512)
        .read_to_end(&mut header)?;
    model_bounds(&header).with_context(|| path.display().to_string())
}

pub(crate) fn model_bounds(header: &[u8]) -> Result<Bounds3d> {
    ensure!(
        header.starts_with(b"ODOL\x38\0\0\0"),
        "Expected compiled ODOL v56"
    );
    let lods = word(&header, 8)? as usize;
    ensure!((1..=64).contains(&lods), "Unexpected ODOL resolution count");
    // The audited DayZ v56 header places the visual box and center after the
    // resolution table and fixed model-info fields.
    let at = 108 + lods * 4;
    let center = [
        float(&header, at)?.into(),
        float(&header, at + 4)?.into(),
        float(&header, at + 8)?.into(),
    ];
    let height = f64::from(float(&header, at - 8)? - float(&header, at - 20)?);
    ensure!(
        center
            .iter()
            .all(|axis: &f64| axis.is_finite() && axis.abs() < 20000.0)
            && height.is_finite()
            && height >= 0.0,
        "Invalid ODOL placement center or bounds"
    );
    let min = [
        f64::from(float(&header, at - 24)?),
        f64::from(float(&header, at - 16)?),
    ];
    let max = [
        f64::from(float(&header, at - 12)?),
        f64::from(float(&header, at - 4)?),
    ];
    ensure!(
        min.iter().chain(&max).all(|axis| axis.is_finite()) && min[0] <= max[0] && min[1] <= max[1],
        "Invalid ODOL projection bounds"
    );
    let corners = [min, [max[0], min[1]], max, [min[0], max[1]]];
    Ok(Bounds3d {
        center,
        height,
        corners,
    })
}

fn matrix(p: &Placement, model: &Bounds3d) -> Result<[f32; 12]> {
    ensure!(
        (0.0..WORLD_SIZE).contains(&p.x)
            && (0.0..WORLD_SIZE).contains(&p.z)
            && p.y.is_finite()
            && p.y.abs() < 1000.0
            && p.yaw.is_finite()
            && (-90.0..=90.0).contains(&p.pitch)
            && (-180.0..=180.0).contains(&p.roll)
            && p.scale.is_finite()
            && p.scale > 0.0,
        "Invalid placement {}",
        p.id
    );
    let scale = if let Some(height) = p.height {
        ensure!(
            height.is_finite() && height > 0.0 && model.height > 0.0,
            "Invalid target height {}",
            p.id
        );
        p.scale * height / model.height
    } else {
        p.scale
    };
    ensure!(
        (0.01..=10.0).contains(&scale),
        "Unsafe model scale in {}",
        p.id
    );
    let (sin_yaw, cos_yaw) = p.yaw.to_radians().sin_cos();
    let (sin_pitch, cos_pitch) = p.pitch.to_radians().sin_cos();
    let (sin_roll, cos_roll) = p.roll.to_radians().sin_cos();
    // DayZ uses east/up/north. The fit defines positive pitch as nose-up
    // and positive roll as right-side-down around the new forward axis.
    let horizontal_right = [cos_yaw, 0.0, -sin_yaw];
    let pitched_up = [-sin_yaw * sin_pitch, cos_pitch, -cos_yaw * sin_pitch];
    let x: [f64; 3] = std::array::from_fn(|i| {
        scale * (horizontal_right[i] * cos_roll - pitched_up[i] * sin_roll)
    });
    let y: [f64; 3] = std::array::from_fn(|i| {
        scale * (pitched_up[i] * cos_roll + horizontal_right[i] * sin_roll)
    });
    let z = [sin_yaw * cos_pitch, sin_pitch, cos_yaw * cos_pitch].map(|v| v * scale);
    let mut matrix = [0.0; 12];
    for (index, value) in x.into_iter().chain(y).chain(z).enumerate() {
        matrix[index] = value as f32;
    }
    for (index, anchor) in [p.x, p.y, p.z].into_iter().enumerate() {
        matrix[9 + index] = (anchor
            + x[index] * model.center[0]
            + y[index] * model.center[1]
            + z[index] * model.center[2]) as f32;
    }
    Ok(matrix)
}

fn write_object(out: &mut impl Write, p: &Placement, model: &Bounds3d, id: u32) -> Result<()> {
    for value in matrix(p, model)? {
        out.write_all(&value.to_le_bytes())?;
    }
    out.write_all(&id.to_le_bytes())?;
    let path = p.model.replace('/', "\\");
    out.write_all(&(path.len() as u32).to_le_bytes())?;
    out.write_all(&0u32.to_le_bytes())?;
    out.write_all(path.as_bytes())?;
    Ok(())
}

pub fn compose(source: &Path, plan: &Path, models: &Path, output: &Path) -> Result<()> {
    let data = Terrain::read(source)?;
    let plan_root = plan.parent().context("Placement plan has no parent")?;
    let plan: Plan = read_json(plan)?;
    ensure!(
        plan.version == 1 && !plan.placements.is_empty(),
        "Unsupported or empty placement plan"
    );
    if let Some(expected) = &plan.source_wrp_sha256 {
        ensure!(
            data.sha256() == *expected,
            "Placement plan is bound to another source WRP"
        );
    }
    let mut removals: BTreeSet<_> = plan.remove_ids.iter().copied().collect();
    ensure!(
        removals.len() == plan.remove_ids.len(),
        "Duplicate removal IDs"
    );
    ensure!(!output.exists(), "Use a new composed world path");
    let scratch = output.with_extension(format!("part.{}", std::process::id()));
    let result = (|| {
        let mut out = BufWriter::new(
            OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(&scratch)?,
        );
        let mut offset = data.object_offset()?;
        out.write_all(&data.0[..offset])?;
        let mut object_ids = HashSet::new();
        let mut maximum = 0;
        let terminator = loop {
            let length = word(&data.0, offset + 52)? as usize;
            if length == 0 {
                ensure!(
                    offset + 56 == data.0.len(),
                    "Unexpected data after WRP terminator"
                );
                break &data.0[offset..];
            }
            ensure!(length < 1024, "Invalid WRP model name length");
            let end = offset + OBJECT_BYTES + length;
            let id = word(&data.0, offset + 48)?;
            ensure!(object_ids.insert(id), "Duplicate WRP object ID {id}");
            maximum = maximum.max(id);
            let record = data.0.get(offset..end).context("Truncated 1WZD object")?;
            if !removals.remove(&id) {
                out.write_all(record)?;
            }
            offset = end;
        };
        ensure!(
            removals.is_empty(),
            "Removal IDs are missing from the source: {removals:?}"
        );
        let mut catalog = HashMap::new();
        let mut keys = HashSet::new();
        for name in &plan.placements {
            let source = file_in(plan_root, name)?;
            let mut reader = csv::ReaderBuilder::new()
                .delimiter(b'\t')
                .from_path(&source)?;
            for entry in reader.deserialize::<Placement>() {
                let entry = entry.with_context(|| source.display().to_string())?;
                ensure!(
                    !entry.id.is_empty() && keys.insert(entry.id.clone()),
                    "Duplicate or empty placement ID {}",
                    entry.id
                );
                if !catalog.contains_key(&entry.model) {
                    catalog.insert(entry.model.clone(), model_info(models, &entry.model)?);
                }
                maximum = maximum.checked_add(1).context("WRP object IDs exhausted")?;
                write_object(&mut out, &entry, &catalog[&entry.model], maximum)?;
            }
        }
        ensure!(!keys.is_empty(), "No source placement records");
        out.write_all(terminator)?;
        out.flush()?;
        fs::rename(&scratch, output)?;
        println!(
            "{} original, {} removed, {} appended placements",
            object_ids.len(),
            plan.remove_ids.len(),
            keys.len()
        );
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(scratch);
    }
    result
}

pub fn model_catalog(source: &Path, output: &Path) -> Result<()> {
    let terrain = Terrain::read(source)?;
    let mut models = BTreeSet::new();
    terrain.placements(|_, path, _| {
        let canonical = path.to_ascii_lowercase().replace('\\', "/");
        if canonical.starts_with("riffy/berlinfull/models/") {
            ensure!(
                canonical.ends_with(".p3d")
                    && canonical.split('/').all(|segment| {
                        !segment.is_empty()
                            && !matches!(segment, "." | "..")
                            && segment
                                .bytes()
                                .all(|byte| byte.is_ascii_alphanumeric() || b"-_.".contains(&byte))
                    }),
                "Unsafe custom model path {path:?}",
            );
            models.insert(canonical);
        }
        Ok(())
    })?;
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(output)?;
    let mut writer = BufWriter::new(file);
    for model in &models {
        writeln!(writer, "{model}")?;
    }
    writer.flush()?;
    println!(
        "{} distinct custom model paths in the source WRP",
        models.len()
    );
    Ok(())
}

pub fn check_bake(source: &Path, compiled: &Path, full: bool) -> Result<()> {
    let terrain = Terrain::read(source)?;
    let world = fs::read(compiled)?;
    let (count, models) = compare_baked_world(&terrain, &world, full, full)?;
    if full {
        println!("{count} native object IDs, complete transforms and indexed model paths match the source WRP ({models} distinct model paths)");
    } else {
        println!("{count} native object IDs and positions match the source WRP");
    }
    Ok(())
}

pub fn check_physical_bake(source: &Path, compiled: &Path) -> Result<()> {
    let terrain = Terrain::read(source)?;
    let world = fs::read(compiled)?;
    let (objects, models) = compare_baked_world(&terrain, &world, true, true)?;
    let (heights, material_cells, materials) = physical::check_terrain(&terrain, &world)?;
    println!("{heights} native elevations, {material_cells} material cells, {materials} ordered terrain materials, {objects} object IDs/transforms and {models} indexed model paths match the source WRP");
    Ok(())
}

pub fn check_baked_world(terrain: &Terrain, world: &[u8], check_basis: bool) -> Result<usize> {
    Ok(compare_baked_world(terrain, world, check_basis, false)?.0)
}

fn canonical_model(path: &str) -> String {
    path.to_ascii_lowercase().replace('\\', "/")
}

fn parse_model_table(mut bytes: &[u8], models: &HashMap<String, usize>) -> Option<Vec<usize>> {
    let mut list = Vec::new();
    let mut seen = HashSet::new();
    for _ in 0..models.len() {
        let length = bytes.iter().take(1024).position(|&b| b == 0)?;
        let path = canonical_model(std::str::from_utf8(&bytes[..length]).ok()?);
        let &id = models.get(&path)?;
        if !seen.insert(id) {
            return None;
        }
        list.push(id);
        bytes = &bytes[length + 1..];
    }
    Some(list)
}

fn native_model_table(
    world: &[u8],
    before_objects: usize,
    models: &HashMap<String, usize>,
) -> Result<Vec<usize>> {
    // The audited DayZ OPRW v32 has a counted, NUL-terminated model table.
    // Locate the exact source path set rather than guessing a fixed terrain-layer offset.
    ensure!(
        word(world, 4)? == 32,
        "Expected the verified DayZ OPRW v32 model table"
    );
    let count = u32::try_from(models.len())?.to_le_bytes();
    let data = &world[..before_objects];
    let mut tables = data.windows(4).enumerate().filter_map(|(offset, word)| {
        (word == count)
            .then(|| parse_model_table(&data[offset + 4..], models))
            .flatten()
    });
    let table = tables
        .next()
        .context("Compiled model table differs from source model paths")?;
    ensure!(tables.next().is_none(), "Ambiguous compiled model table");
    Ok(table)
}

fn compare_baked_world(
    terrain: &Terrain,
    world: &[u8],
    check_basis: bool,
    check_models: bool,
) -> Result<(usize, usize)> {
    let mut objects = HashMap::new();
    let mut source_models = HashMap::new();
    let mut control = None;
    terrain.placements(|id, model, raw| {
        let matrix: [u8; 48] = raw[..48].try_into()?;
        let model_id = if check_models {
            let next = source_models.len();
            *source_models.entry(canonical_model(model)).or_insert(next)
        } else {
            0
        };
        ensure!(
            objects.insert(id, (matrix, model_id)).is_none(),
            "Repeated source object {id}"
        );
        control = Some((id, <[u8; 12]>::try_from(&matrix[36..48])?));
        Ok(())
    })?;
    let (control_id, control_position) = control.context("No source records to verify")?;
    ensure!(world.starts_with(b"OPRW"), "Expected the native OPRW build");
    const SIZE: usize = 64;
    let signature = control_id.to_le_bytes();
    let anchor = world
        .windows(SIZE)
        .position(|record| record[..4] == signature && record[44..56] == control_position)
        .context("The compiled WRP is missing the control placement")?;
    let mut start = anchor;
    while let Some(prev) = start.checked_sub(SIZE) {
        let record = &world[prev..start];
        let id = word(record, 0)?;
        if !objects
            .get(&id)
            .is_some_and(|(matrix, _)| matrix[36..48] == record[44..56])
        {
            break;
        }
        start = prev;
    }
    let count = objects.len();
    let records = world
        .get(start..start + SIZE * count)
        .context("Truncated compiled placement table")?;
    let models = if check_models {
        Some(native_model_table(world, start, &source_models)?)
    } else {
        None
    };
    for record in records.chunks_exact(SIZE) {
        let id = word(record, 0)?;
        let (matrix, model) = objects
            .remove(&id)
            .with_context(|| format!("Unknown or repeated native ID {id}"))?;
        ensure!(
            matrix[36..48] == record[44..56] && (!check_basis || matrix[..36] == record[8..44]),
            "Compiled placement differs from source geometry: {id}"
        );
        if let Some(paths) = &models {
            let native_index = word(record, 4)? as usize;
            ensure!(
                paths.get(native_index) == Some(&model),
                "Compiled model path differs for object {id} (model index {native_index})"
            );
        }
    }
    ensure!(
        objects.is_empty(),
        "Some placements are missing from the OPRW"
    );
    Ok((count, source_models.len()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn samples_the_native_diagonal_on_a_nonplanar_cell() {
        let heights = [20., 22., 24., 40.];
        assert_eq!(triangle_height(0.25, 0.25, heights), 21.5);
        assert_eq!(triangle_height(0.75, 0.75, heights), 31.5);
        assert_eq!(triangle_height(0.5, 0.5, heights), 23.);
    }

    #[test]
    fn converts_absolute_point_using_rotated_compiled_center() {
        let entry = Placement {
            id: "city-building-1".into(),
            model: "riffy/test/house.p3d".into(),
            x: 100.0,
            y: 35.0,
            z: 200.0,
            yaw: 90.0,
            scale: 1.0,
            height: Some(20.0),
            pitch: 0.0,
            roll: 0.0,
        };
        let model = Bounds3d {
            center: [2.0, 3.0, 4.0],
            height: 10.0,
            corners: [[0.0; 2]; 4],
        };
        let output = matrix(&entry, &model).unwrap();
        assert_eq!(&output[9..], &[108.0, 41.0, 196.0]);
        assert_eq!(output[5], 0.0_f32);
    }

    #[test]
    fn z_forward_pitches_up_and_x_right_rolls_down_with_rotated_center() {
        let fixture = "id\tmodel\tx\ty\tz\tyaw\tscale\tpitch\troll\nroad\tdz/a.p3d\t100\t35\t200\t90\t1\t30\t60\n";
        let mut reader = csv::ReaderBuilder::new()
            .delimiter(b'\t')
            .from_reader(fixture.as_bytes());
        let placement = reader.deserialize::<Placement>().next().unwrap().unwrap();
        let model = Bounds3d {
            center: [2.0, 3.0, 4.0],
            height: 10.0,
            corners: [[0.0; 2]; 4],
        };
        let expected = [
            0.4330127, -0.75, -0.5, -0.25, 0.4330127, -0.8660254, 0.8660254, 0.5, 0.0, 103.580127,
            36.799038, 196.401924,
        ];
        let actual = matrix(&placement, &model).unwrap().map(f64::from);
        for (result, target) in actual.into_iter().zip(expected) {
            assert!((result - target).abs() < 0.00002, "{actual:?}");
        }
    }
}
