//! Stream one Berlin survey LAS 1.4 tile into georeferenced one-metre height rasters.

use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{self, BufReader, BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const HEADER_BYTES: usize = 375;
const CHUNK_BYTES: usize = 128 * 1024;
const MAX_CELLS: usize = 4_000_000;
const MIN_ELEVATION: f32 = -20.0;
const MAX_ELEVATION: f32 = 800.0;
const NODATA: f32 = -9999.0;
const BANDS: [&str; 3] = [
    "ground_min_m",
    "surface_max_m",
    "height_above_same_cell_ground_m",
];

fn item<const N: usize>(data: &[u8], offset: usize) -> [u8; N] {
    data[offset..offset + N].try_into().unwrap()
}

struct HashReader<R> {
    inner: R,
    hash: Sha256,
    bytes: u64,
}

impl<R: Read> Read for HashReader<R> {
    fn read(&mut self, data: &mut [u8]) -> io::Result<usize> {
        let n = self.inner.read(data)?;
        self.hash.update(&data[..n]);
        self.bytes += n as u64;
        Ok(n)
    }
}

fn discard(input: &mut impl Read, n: u64) -> Result<()> {
    ensure!(
        io::copy(&mut input.take(n), &mut io::sink())? == n,
        "Truncated LAS metadata"
    );
    Ok(())
}

#[derive(Serialize)]
struct Projection {
    horizontal_crs: &'static str,
    vertical_crs: &'static str,
    horizontal_in_las_metadata: bool,
    vertical_in_las_metadata: bool,
}

impl Projection {
    fn berlin() -> Self {
        Self {
            horizontal_crs: "EPSG:25833",
            vertical_crs: "EPSG:7837",
            horizontal_in_las_metadata: false,
            vertical_in_las_metadata: false,
        }
    }

    fn check(&mut self, kind: u16, data: &[u8]) -> Result<()> {
        match kind {
            // LAS Coordinate System WKT, distinct from the Math Transform WKT (2111).
            2112 => {
                let wkt: String = std::str::from_utf8(data)?
                    .chars()
                    .filter(|c| !c.is_ascii_whitespace() && *c != '"')
                    .collect::<String>()
                    .to_ascii_uppercase();
                ensure!(
                    wkt.contains("EPSG,25833]")
                        || (wkt.contains("ETRS89") && wkt.contains("UTMZONE33N")),
                    "LAS coordinate system contradicts Berlin EPSG:25833"
                );
                self.horizontal_in_las_metadata = true;
                if wkt.contains("VERT_CS[") || wkt.contains("VERTCRS[") {
                    ensure!(
                        wkt.contains("DHHN2016") || wkt.contains("EPSG,7837]"),
                        "LAS vertical datum contradicts Berlin DHHN2016"
                    );
                    self.vertical_in_las_metadata = true;
                }
            }
            // GeoTIFF GeoKeyDirectoryTag. Explicit EPSG integer keys use location zero.
            34735 => {
                ensure!(data.len() >= 8, "Truncated LAS GeoKey directory");
                let n = usize::from(u16::from_le_bytes(item(data, 6)));
                ensure!(8 + 8 * n <= data.len(), "Truncated LAS GeoKey entries");
                for key in data[8..8 + 8 * n].chunks_exact(8) {
                    let id = u16::from_le_bytes(item(key, 0));
                    let value = u16::from_le_bytes(item(key, 6));
                    if u16::from_le_bytes(item(key, 2)) != 0
                        || u16::from_le_bytes(item(key, 4)) != 1
                        || value == 32767
                    {
                        continue;
                    }
                    match id {
                        3072 => {
                            ensure!(value == 25833, "LAS projected CRS is EPSG:{value}");
                            self.horizontal_in_las_metadata = true;
                        }
                        4096 => {
                            ensure!(value == 7837, "LAS vertical CRS is EPSG:{value}");
                            self.vertical_in_las_metadata = true;
                        }
                        _ => {}
                    }
                }
            }
            _ => {}
        }
        Ok(())
    }
}

fn metadata_record(
    input: &mut impl Read,
    projection: &mut Projection,
    user: &[u8],
    kind: u16,
    size: u64,
) -> Result<()> {
    let name = user.split(|b| *b == 0).next().unwrap();
    if name != b"LASF_Projection" || !matches!(kind, 2112 | 34735) {
        return discard(input, size);
    }
    ensure!(size <= 65_535, "LAS projection record exceeds 64 KiB");
    let mut payload = vec![0; size as usize];
    input.read_exact(&mut payload)?;
    projection.check(kind, &payload)
}

#[derive(Serialize)]
struct Layout {
    west_m: i32,
    south_m: i32,
    width: usize,
    height: usize,
}

impl Layout {
    fn from_header(data: &[u8]) -> Result<Self> {
        let f = |offset| f64::from_le_bytes(item(data, offset));
        let [xmin, xmax, ymin, ymax] = [f(187), f(179), f(203), f(195)];
        ensure!(
            300_000.0 <= xmin
                && xmin <= xmax
                && xmax <= 500_000.0
                && 5_700_000.0 <= ymin
                && ymin <= ymax
                && ymax <= 5_900_000.0,
            "LAS XY bounds are outside the Berlin UTM survey region"
        );
        let west = xmin.floor() as i32;
        let south = ymin.floor() as i32;
        let width = (xmax.ceil() as i32 - west).max(1) as usize;
        let height = (ymax.ceil() as i32 - south).max(1) as usize;
        ensure!(
            width.checked_mul(height).is_some_and(|n| n <= MAX_CELLS),
            "ALS input exceeds the one-tile raster limit ({MAX_CELLS} cells)"
        );
        Ok(Self {
            west_m: west,
            south_m: south,
            width,
            height,
        })
    }

    fn cell(&self, x: f64, y: f64) -> Option<usize> {
        let u = (x - f64::from(self.west_m)).floor();
        let v = (y - f64::from(self.south_m)).floor();
        if u >= 0.0 && u < self.width as f64 && v >= 0.0 && v < self.height as f64 {
            Some((self.height - 1 - v as usize) * self.width + u as usize)
        } else {
            None
        }
    }

    fn north(&self) -> i32 {
        self.south_m + self.height as i32
    }
}

#[derive(Default, Serialize)]
struct Counts {
    ground_returns: u64,
    surface_returns: u64,
    rejected_synthetic_or_withheld: u64,
    rejected_noise_class: u64,
    rejected_elevation_range: u64,
    skipped_other_class: u64,
    skipped_outside_upper_exclusive_grid: u64,
}

struct Tile {
    layout: Layout,
    projection: Projection,
    counts: Counts,
    raw_classes: BTreeMap<u8, u64>,
    point_format: u8,
    point_record_bytes: usize,
    source_returns: u64,
    source_bytes: u64,
    source_sha256: String,
    ground: Vec<f32>,
    surface: Vec<f32>,
}

fn read_tile(source: impl Read) -> Result<Tile> {
    let mut input = HashReader {
        inner: source,
        hash: Sha256::new(),
        bytes: 0,
    };
    let mut header = [0; HEADER_BYTES];
    input
        .read_exact(&mut header)
        .context("Read LAS 1.4 header")?;
    ensure!(
        &header[..4] == b"LASF" && header[24..26] == [1, 4],
        "Expected an uncompressed LAS 1.4 file"
    );
    let point_format = header[104];
    let min_record = match point_format {
        6 => 30,
        7 => 36,
        8 => 38,
        9 => 59,
        10 => 67,
        _ => bail!("Unsupported or compressed LAS point format {point_format}"),
    };
    let record = usize::from(u16::from_le_bytes(item(&header, 105)));
    ensure!(
        (min_record..=4096).contains(&record),
        "Invalid LAS point record length {record} for format {point_format}"
    );
    let header_size = u64::from(u16::from_le_bytes(item(&header, 94)));
    let point_offset = u64::from(u32::from_le_bytes(item(&header, 96)));
    let vlrs = u32::from_le_bytes(item(&header, 100));
    let point_count = u64::from_le_bytes(item(&header, 247));
    let f = |offset| f64::from_le_bytes(item(&header, offset));
    let scale = [f(131), f(139), f(147)];
    let offset = [f(155), f(163), f(171)];
    ensure!(
        scale.iter().all(|v| v.is_finite() && *v > 0.0) && offset.iter().all(|v| v.is_finite()),
        "Invalid LAS coordinate scale or offset"
    );
    ensure!(
        header_size >= HEADER_BYTES as u64 && point_offset >= header_size,
        "Invalid LAS point data offset"
    );

    let mut projection = Projection::berlin();
    discard(&mut input, header_size - HEADER_BYTES as u64)?;
    for _ in 0..vlrs {
        let mut vlr = [0; 54];
        ensure!(
            input.bytes + 54 <= point_offset,
            "VLR extends into point data"
        );
        input.read_exact(&mut vlr)?;
        let size = u64::from(u16::from_le_bytes(item(&vlr, 20)));
        ensure!(
            input.bytes + size <= point_offset,
            "VLR payload extends into point data"
        );
        let kind = u16::from_le_bytes(item(&vlr, 18));
        metadata_record(&mut input, &mut projection, &vlr[2..18], kind, size)?;
    }
    let padding = point_offset - input.bytes;
    discard(&mut input, padding)?;

    let layout = Layout::from_header(&header)?;
    let cells = layout.width * layout.height;
    let mut ground = vec![NODATA; cells];
    let mut surface = vec![NODATA; cells];
    let mut counts = Counts::default();
    let mut raw = [0u64; 256];
    let per_chunk = CHUNK_BYTES / record;
    let mut chunk = vec![0; per_chunk * record];
    let mut remaining = point_count;
    while remaining != 0 {
        let n = remaining.min(per_chunk as u64) as usize;
        let block = &mut chunk[..n * record];
        input
            .read_exact(block)
            .context("Read declared LAS point records")?;
        for point in block.chunks_exact(record) {
            let raw_class = point[16];
            raw[usize::from(raw_class)] += 1;
            // LAS 1.4 extended point format flags: synthetic and withheld.
            if point[15] & 0b0101 != 0 {
                counts.rejected_synthetic_or_withheld += 1;
                continue;
            }
            if matches!(raw_class, 7 | 18) {
                counts.rejected_noise_class += 1;
                continue;
            }
            if !matches!(raw_class, 2..=6) {
                counts.skipped_other_class += 1;
                continue;
            }
            let position = |axis| {
                f64::from(i32::from_le_bytes(item(point, axis * 4))) * scale[axis] + offset[axis]
            };
            let z = position(2) as f32;
            if !(MIN_ELEVATION..=MAX_ELEVATION).contains(&z) {
                counts.rejected_elevation_range += 1;
                continue;
            }
            let Some(cell) = layout.cell(position(0), position(1)) else {
                counts.skipped_outside_upper_exclusive_grid += 1;
                continue;
            };
            if raw_class == 2 {
                let previous = ground[cell];
                ground[cell] = if previous == NODATA {
                    z
                } else {
                    previous.min(z)
                };
                counts.ground_returns += 1;
            } else {
                surface[cell] = surface[cell].max(z);
                counts.surface_returns += 1;
            }
        }
        remaining -= n as u64;
    }

    let evlr_offset = u64::from_le_bytes(item(&header, 235));
    let evlrs = u32::from_le_bytes(item(&header, 243));
    if evlrs != 0 {
        ensure!(evlr_offset >= input.bytes, "Invalid LAS EVLR offset");
        let gap = evlr_offset - input.bytes;
        discard(&mut input, gap)?;
        for _ in 0..evlrs {
            let mut vlr = [0; 60];
            input.read_exact(&mut vlr)?;
            let kind = u16::from_le_bytes(item(&vlr, 18));
            let size = u64::from_le_bytes(item(&vlr, 20));
            metadata_record(&mut input, &mut projection, &vlr[2..18], kind, size)?;
        }
    }
    // Consume every remaining byte so the digest identifies the entire source,
    // and so a ZIP reader can verify this member's CRC before publication.
    if point_format <= 8 {
        let mut extra = [0; 1];
        ensure!(
            input.read(&mut extra)? == 0,
            "Unexpected bytes after LAS points and EVLR records"
        );
    } else {
        io::copy(&mut input, &mut io::sink())?;
    }

    Ok(Tile {
        layout,
        projection,
        counts,
        raw_classes: raw
            .into_iter()
            .enumerate()
            .filter(|(_, n)| *n != 0)
            .map(|(class, n)| (class as u8, n))
            .collect(),
        point_format,
        point_record_bytes: record,
        source_returns: point_count,
        source_bytes: input.bytes,
        source_sha256: format!("{:x}", input.hash.finalize()),
        ground,
        surface,
    })
}

fn digest(path: &Path) -> Result<String> {
    let mut file = File::open(path)?;
    let mut hash = Sha256::new();
    io::copy(&mut file, &mut hash)?;
    Ok(format!("{:x}", hash.finalize()))
}

struct Stage(PathBuf);

impl Drop for Stage {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn publish(tile: Tile, output: &Path) -> Result<()> {
    let name = output
        .file_name()
        .context("Expected an output directory name")?;
    let staging = output.with_file_name(format!(
        ".{}.als-{}",
        name.to_string_lossy(),
        std::process::id()
    ));
    fs::create_dir(&staging).with_context(|| format!("Create {}", staging.display()))?;
    let stage = Stage(staging);
    let heights = stage.0.join("heights.f32le");
    let mut plane = BufWriter::new(File::create(&heights)?);
    let mut populated = [0usize; 3];
    for (band, values) in [&tile.ground, &tile.surface].into_iter().enumerate() {
        for &value in values {
            plane.write_all(&value.to_le_bytes())?;
            populated[band] += usize::from(value != NODATA);
        }
    }
    for (&ground, &surface) in tile.ground.iter().zip(&tile.surface) {
        let above_ground = if ground != NODATA && surface > ground {
            populated[2] += 1;
            surface - ground
        } else {
            NODATA
        };
        plane.write_all(&above_ground.to_le_bytes())?;
    }
    plane.flush()?;
    plane.get_ref().sync_all()?;

    let layout = &tile.layout;
    let vrt = stage.0.join("heights.vrt");
    let mut geo = File::create(&vrt)?;
    writeln!(
        geo,
        "<VRTDataset rasterXSize=\"{}\" rasterYSize=\"{}\">",
        layout.width, layout.height
    )?;
    writeln!(geo, "  <SRS>EPSG:25833</SRS>")?;
    writeln!(
        geo,
        "  <GeoTransform>{}, 1, 0, {}, 0, -1</GeoTransform>",
        layout.west_m,
        layout.north()
    )?;
    for (i, band) in BANDS.into_iter().enumerate() {
        writeln!(
            geo,
            "  <VRTRasterBand dataType=\"Float32\" band=\"{}\" subClass=\"VRTRawRasterBand\">
    <Description>{band}</Description>
    <NoDataValue>{NODATA}</NoDataValue>
    <SourceFilename relativeToVRT=\"1\">heights.f32le</SourceFilename>
    <ImageOffset>{}</ImageOffset>
    <PixelOffset>4</PixelOffset>
    <LineOffset>{}</LineOffset>
    <ByteOrder>LSB</ByteOrder>
  </VRTRasterBand>",
            i + 1,
            i * layout.width * layout.height * 4,
            layout.width * 4
        )?;
    }
    writeln!(geo, "</VRTDataset>")?;
    geo.sync_all()?;

    let receipt = json!({
        "format": "riffy-berlin-als-tile-1",
        "source": {
            "sha256": tile.source_sha256, "bytes": tile.source_bytes,
            "las_version": "1.4", "point_format": tile.point_format,
            "point_record_bytes": tile.point_record_bytes, "returns": tile.source_returns,
        },
        "reference": tile.projection,
        "missing_projection_metadata_basis": "Berlin official primary ALS survey product",
        "grid": &tile.layout,
        "cell_size_m": 1,
        "row_order": "north_to_south",
        "bounds": "west_and_south_inclusive_east_and_north_exclusive",
        "bands": BANDS,
        "populated_cells_by_band": populated,
        "nodata": NODATA,
        "accepted_elevation_range_m": [MIN_ELEVATION, MAX_ELEVATION],
        "class_selection": {
            "ground": [2],
            "surface": [3, 4, 5, 6],
            "surface_semantics": "mixed above-ground returns; vegetation needs independent evidence",
        },
        "input_classes": tile.raw_classes,
        "returns": tile.counts,
        "output_sha256": {"heights.f32le": digest(&heights)?, "heights.vrt": digest(&vrt)?},
    });
    let mut file = File::create(stage.0.join("proof.json"))?;
    serde_json::to_writer_pretty(&mut file, &receipt)?;
    writeln!(file)?;
    file.sync_all()?;
    File::open(&stage.0)?.sync_all()?;
    ensure!(
        !output.exists(),
        "ALS output already exists: {}",
        output.display()
    );
    fs::rename(&stage.0, output).context("Publish verified ALS tile")?;
    let parent = output
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    File::open(parent)?.sync_all()?;
    Ok(())
}

pub fn run(source: &Path, output: &Path) -> Result<()> {
    ensure!(
        !output.exists(),
        "ALS output already exists: {}",
        output.display()
    );
    let file = File::open(source).with_context(|| format!("Open {}", source.display()))?;
    publish(read_tile(BufReader::new(file))?, output)
}

pub fn run_zip(source: &Path, member: &str, output: &Path) -> Result<()> {
    ensure!(
        !output.exists(),
        "ALS output already exists: {}",
        output.display()
    );
    ensure!(
        member.to_ascii_lowercase().ends_with(".las")
            && member.split('/').all(|part| {
                !part.is_empty()
                    && part != "."
                    && part != ".."
                    && !part.starts_with('-')
                    && part
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
            }),
        "Expected one literal relative .las archive member"
    );
    let archive = source
        .canonicalize()
        .with_context(|| format!("Open {}", source.display()))?;
    let listing = Command::new("unzip")
        .args(["-Z", "-1"])
        .arg(&archive)
        .arg(member)
        .output()
        .context("List LAS member with Info-ZIP unzip")?;
    ensure!(
        listing.status.success() && String::from_utf8_lossy(&listing.stdout).trim_end() == member,
        "ZIP did not contain exactly one literal member {member}"
    );

    let mut child = Command::new("unzip")
        .arg("-p")
        .arg(archive)
        .arg(member)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .spawn()
        .context("Stream LAS member with Info-ZIP unzip")?;
    let result = read_tile(child.stdout.take().unwrap());
    if result.is_err() {
        let _ = child.kill();
    }
    let status = child.wait().context("Wait for LAS ZIP integrity check")?;
    let tile = result?;
    ensure!(
        status.success(),
        "ZIP decompressor did not validate {member}: {status}"
    );
    publish(tile, output)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture(points: &[(i32, i32, i32, u8, u8)]) -> Vec<u8> {
        let mut bytes = vec![0; HEADER_BYTES];
        bytes[..4].copy_from_slice(b"LASF");
        bytes[24..26].copy_from_slice(&[1, 4]);
        bytes[94..96].copy_from_slice(&(HEADER_BYTES as u16).to_le_bytes());
        bytes[96..100].copy_from_slice(&(HEADER_BYTES as u32).to_le_bytes());
        bytes[104] = 6;
        bytes[105..107].copy_from_slice(&38u16.to_le_bytes());
        for (offset, number) in [
            (131, 0.01f64),
            (139, 0.01),
            (147, 0.01),
            (155, 385_000.0),
            (163, 5_818_000.0),
            (179, 385_002.0),
            (187, 385_000.0),
            (195, 5_818_002.0),
            (203, 5_818_000.0),
        ] {
            bytes[offset..offset + 8].copy_from_slice(&number.to_le_bytes());
        }
        bytes[247..255].copy_from_slice(&(points.len() as u64).to_le_bytes());
        for &(x, y, z, flags, class) in points {
            let mut raw = [0; 38];
            raw[..4].copy_from_slice(&x.to_le_bytes());
            raw[4..8].copy_from_slice(&y.to_le_bytes());
            raw[8..12].copy_from_slice(&z.to_le_bytes());
            raw[15] = flags;
            raw[16] = class;
            bytes.extend_from_slice(&raw);
        }
        bytes
    }

    #[test]
    fn streams_mixed_surface_classes_and_excludes_noise_and_upper_edges() -> Result<()> {
        let data = fixture(&[
            (25, 125, 3500, 0, 2),
            (25, 125, 3400, 0, 2),
            (25, 125, 4800, 0, 3),
            (25, 125, 5100, 0, 5),
            (25, 125, 9100, 4, 5),
            (25, 125, 6300, 0, 18),
            (25, 125, -14_952, 0, 5),
            (25, 125, 7000, 0, 1),
            (125, 25, 3900, 0, 6),
            (200, 125, 7000, 0, 5),
        ]);
        let tile = read_tile(data.as_slice())?;
        assert_eq!(tile.ground, [34.0, NODATA, NODATA, NODATA]);
        assert_eq!(tile.surface, [51.0, NODATA, NODATA, 39.0]);
        assert_eq!(tile.counts.ground_returns, 2);
        assert_eq!(tile.counts.surface_returns, 3);
        assert_eq!(tile.counts.rejected_synthetic_or_withheld, 1);
        assert_eq!(tile.counts.rejected_noise_class, 1);
        assert_eq!(tile.counts.rejected_elevation_range, 1);
        assert_eq!(tile.counts.skipped_other_class, 1);
        assert_eq!(tile.counts.skipped_outside_upper_exclusive_grid, 1);
        assert_eq!(tile.source_bytes, data.len() as u64);
        assert_eq!(tile.source_sha256, format!("{:x}", Sha256::digest(&data)));
        assert!(!tile.projection.horizontal_in_las_metadata);
        Ok(())
    }

    #[test]
    fn fails_closed_on_truncated_las_and_other_crs() {
        let mut data = fixture(&[(25, 125, 3500, 0, 2)]);
        data.pop();
        assert!(read_tile(data.as_slice()).is_err());
        let mut projection = Projection::berlin();
        assert!(projection
            .check(2112, br#"PROJCRS["WGS84",ID["EPSG",32633]]"#)
            .is_err());
        assert!(projection
            .check(
                2112,
                br#"COMPOUNDCRS["Berlin",PROJCRS["ETRS89 / UTM zone 33N",ID["EPSG",25833]],VERTCRS["DHHN2016 height",ID["EPSG",7837]]]"#,
            )
            .is_ok());
        assert!(projection.horizontal_in_las_metadata && projection.vertical_in_las_metadata);
    }
}
