use super::{Tile, TILE_WIDTH};
use anyhow::{ensure, Context, Result};
use std::io::{BufRead, BufReader, Read};
use std::path::Path;
use std::process::{Command, Stdio};

const MAX_LINE_BYTES: u64 = 128;
const VOID_HEIGHT: f32 = -9999.0;

pub(super) struct Raster {
    heights: Vec<f32>,
    pub(super) samples: usize,
}

impl Raster {
    fn new() -> Self {
        Self {
            heights: vec![f32::NEG_INFINITY; TILE_WIDTH * TILE_WIDTH],
            samples: 0,
        }
    }

    pub(super) fn height(&self, x: usize, z: usize) -> f32 {
        self.heights[z * TILE_WIDTH + x]
    }

    pub(super) fn read_zip(archive: &Path, tile: Tile) -> Result<Self> {
        let archive = archive.canonicalize()?;
        let contents = Command::new("unzip")
            .arg("-Z1")
            .arg(&archive)
            .output()
            .context("Listing XYZ archive with unzip")?;
        ensure!(
            contents.status.success(),
            "Cannot list {}",
            archive.display()
        );
        let listed = String::from_utf8(contents.stdout).context("Invalid archive member list")?;
        let files = listed.lines().collect::<Vec<_>>();
        ensure!(
            files.len() == 1,
            "Expected exactly one XYZ member in {}",
            archive.display()
        );
        let member = files[0];
        ensure!(
            member.ends_with(".xyz")
                && member
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'.')),
            "Invalid XYZ archive member {member:?}"
        );
        let mut unzip = Command::new("unzip")
            .arg("-p")
            .arg(&archive)
            .arg(member)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .spawn()
            .context("Reading XYZ archive with unzip")?;
        let output = unzip.stdout.take().context("Missing unzip output")?;
        let raster = Self::read_xyz(BufReader::with_capacity(64 * 1024, output), tile);
        let status = unzip.wait()?;
        let raster = raster.with_context(|| format!("Reading {}", archive.display()))?;
        ensure!(
            status.success(),
            "XYZ extraction or archive CRC failed for {}",
            archive.display()
        );
        Ok(raster)
    }

    pub(super) fn read_xyz(mut input: impl BufRead, tile: Tile) -> Result<Self> {
        let mut raster = Self::new();
        let mut line = String::new();
        let mut entries = 0;
        loop {
            line.clear();
            let bytes = input
                .by_ref()
                .take(MAX_LINE_BYTES + 1)
                .read_line(&mut line)?;
            if bytes == 0 {
                break;
            }
            ensure!(bytes as u64 <= MAX_LINE_BYTES, "XYZ record is too long");
            let mut fields = line.split_ascii_whitespace();
            let (Some(e), Some(n), Some(h), None) =
                (fields.next(), fields.next(), fields.next(), fields.next())
            else {
                anyhow::bail!("Expected three XYZ fields on line {}", entries + 1);
            };
            let x = cell(e, tile.easting)?;
            let z = cell(n, tile.northing)?;
            let elevation = h.parse::<f32>().context("Invalid XYZ height")?;
            let slot = &mut raster.heights[z * TILE_WIDTH + x];
            ensure!(
                *slot == f32::NEG_INFINITY,
                "Duplicate XYZ sample at {e} {n}"
            );
            if elevation == VOID_HEIGHT {
                *slot = f32::NAN;
            } else {
                ensure!(
                    (-100.0..=500.0).contains(&elevation),
                    "Implausible Berlin elevation at {e} {n}"
                );
                *slot = elevation;
                raster.samples += 1;
            }
            entries += 1;
        }
        ensure!(entries > 0, "Empty XYZ tile");
        Ok(raster)
    }
}

fn cell(field: &str, origin: i32) -> Result<usize> {
    let coordinate = field.parse::<f64>().context("Invalid XYZ coordinate")?;
    let offset = coordinate - f64::from(origin) - 0.5;
    ensure!(
        (0.0..TILE_WIDTH as f64).contains(&offset) && offset.fract() == 0.0,
        "XYZ sample {coordinate} is not a 1 m pixel center in the declared tile"
    );
    Ok(offset as usize)
}
