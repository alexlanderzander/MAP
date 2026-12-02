//! Append one surveyed Wannsee pond to the corrected Berlin 1WZD for a native A/B test.
use std::fs::{File, OpenOptions};
use std::io::{self, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::Path;

const MODEL: &[u8] = b"dz\\water\\ponds\\lake_50x50.p3d";
const GRID: u64 = 4096;
const HEADER: u64 = 24;
const EXPECTED_OBJECTS: u32 = 288_496;
const POSITION: [f32; 3] = [7776.0, 29.410, 14196.0];
const BED: f32 = 22.910;

fn require(condition: bool, message: &str) -> io::Result<()> {
    if condition {
        Ok(())
    } else {
        Err(io::Error::new(io::ErrorKind::InvalidData, message))
    }
}

fn u32_from(bytes: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap())
}

fn word(reader: &mut impl Read) -> io::Result<u32> {
    let mut buffer = [0; 4];
    reader.read_exact(&mut buffer)?;
    Ok(u32_from(&buffer, 0))
}

fn pond_center(path: &Path) -> io::Result<[f32; 3]> {
    let mut data = [0; 512];
    File::open(path)?.read_exact(&mut data)?;
    require(
        data.starts_with(b"ODOL\x38\0\0\0"),
        "Expected the stock ODOL v56",
    )?;
    let lods = u32_from(&data, 8);
    require(lods == 4, "Expected the four stock square-pond LODs")?;
    let offset = 12 + lods as usize * 4 + 96;
    let center = std::array::from_fn(|i| f32::from_bits(u32_from(&data, offset + 4 * i)));
    let measured = [-0.0810709, -0.0000006696546, 0.0010156631];
    require(
        center
            .iter()
            .zip(measured)
            .all(|(&x, y)| (x - y).abs() <= 0.000001),
        "Pond ODOL center differs from the measured stock square",
    )?;
    Ok(center)
}

fn scan(reader: &mut BufReader<File>, byte_count: u64) -> io::Result<(u64, u32)> {
    let mut signature = [0; 4];
    reader.read_exact(&mut signature)?;
    require(&signature == b"1WZD", "Expected an unbinarized 1WZD source")?;
    for dims in [1024, 1024, GRID as u32, GRID as u32, 48.0f32.to_bits()] {
        require(word(reader)? == dims, "Incorrect Berlin WRP grid")?;
    }
    // The five by five native vertices inside the 52 m square pond.
    for row in (14196 / 12 - 2)..=(14196 / 12 + 2) {
        for column in (7776 / 12 - 2)..=(7776 / 12 + 2) {
            reader.seek(SeekFrom::Start(HEADER + (row * GRID + column) * 4))?;
            let y = f32::from_bits(word(reader)?);
            require(
                (y - BED).abs() <= 0.01,
                "Candidate lacks the measured Wannsee lakebed",
            )?;
        }
    }
    reader.seek(SeekFrom::Start(HEADER + GRID * GRID * 4 + 1024 * 1024 * 2))?;
    let materials = word(reader)?;
    require(
        (2..=65_536).contains(&materials) && word(reader)? == 0,
        "Invalid material table",
    )?;
    for _ in 1..materials {
        let length = word(reader)?;
        require(length < 1024, "Invalid WRP material name length")?;
        reader.seek_relative(length.into())?;
        require(word(reader)? == 0, "Invalid WRP material delimiter")?;
    }
    let (mut count, mut highest_id) = (0u32, 0u32);
    let mut fields = [0; 56];
    let mut model = [0; 1024];
    loop {
        reader.read_exact(&mut fields)?;
        let length = u32_from(&fields, 52) as usize;
        if length == 0 {
            let end = reader.stream_position()?;
            require(
                count == EXPECTED_OBJECTS && end == byte_count,
                "Source does not match the corrected Berlin control",
            )?;
            let next = highest_id.checked_add(1).ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidData, "No spare WRP object ID")
            })?;
            return Ok((end - 56, next));
        }
        require(length < model.len(), "Invalid WRP model name length")?;
        word(reader)?; // Preserve the existing underground flag.
        reader.read_exact(&mut model[..length])?;
        require(
            !model[..length].eq_ignore_ascii_case(MODEL),
            "Source already contains a static square pond",
        )?;
        highest_id = highest_id.max(u32_from(&fields, 48));
        count += 1;
    }
}

fn record(id: u32, center: [f32; 3]) -> Vec<u8> {
    let mut output = Vec::new();
    for value in [
        1.,
        0.,
        0.,
        0.,
        1.,
        0.,
        0.,
        0.,
        1.,
        POSITION[0] + center[0],
        POSITION[1] + center[1],
        POSITION[2] + center[2],
    ] {
        output.extend(value.to_le_bytes());
    }
    for value in [id, MODEL.len() as u32, 0] {
        output.extend(value.to_le_bytes());
    }
    output.extend(MODEL);
    output
}

fn compare(source: &Path, output: &Path, split: u64, new_record: &[u8]) -> io::Result<()> {
    let mut a = BufReader::new(File::open(source)?);
    let mut b = BufReader::new(File::open(output)?);
    let (mut original, mut candidate) = ([0; 64 * 1024], [0; 64 * 1024]);
    let mut left = split;
    while left != 0 {
        let bytes = left.min(original.len() as u64) as usize;
        a.read_exact(&mut original[..bytes])?;
        b.read_exact(&mut candidate[..bytes])?;
        require(
            original[..bytes] == candidate[..bytes],
            "Existing WRP bytes changed",
        )?;
        left -= bytes as u64;
    }
    b.read_exact(&mut candidate[..new_record.len()])?;
    require(
        &candidate[..new_record.len()] == new_record,
        "Written pond transform differs",
    )?;
    a.read_exact(&mut original[..56])?;
    b.read_exact(&mut candidate[..56])?;
    require(
        original[..56] == candidate[..56] && b.read(&mut candidate[..1])? == 0,
        "WRP terminator changed",
    )
}

fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let [source, model, output] = args.as_slice() else {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Usage: append_static_pond CORRECTED_1WZD STOCK_LAKE_50X50_P3D NEW_1WZD",
        ));
    };
    let (source, model, output) = (Path::new(source), Path::new(model), Path::new(output));
    let mut reader = BufReader::new(File::open(source)?);
    let bytes = reader.get_ref().metadata()?.len();
    let (split, id) = scan(&mut reader, bytes)?;
    let new_record = record(id, pond_center(model)?);
    reader.rewind()?;
    let mut writer = BufWriter::new(
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(output)?,
    );
    require(
        io::copy(&mut (&mut reader).take(split), &mut writer)? == split,
        "Truncated source WRP",
    )?;
    writer.write_all(&new_record)?;
    require(
        io::copy(&mut reader, &mut writer)? == 56,
        "Source WRP terminator missing",
    )?;
    writer.flush()?;
    compare(source, output, split, &new_record)?;
    println!("Verified {EXPECTED_OBJECTS} identical original objects, all terrain bytes and one appended pond (id {id}, {} bytes) at X7776 Y29.410 Z14196.", new_record.len());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pond_record_has_identity_transform_and_uses_the_odols_center() {
        let data = record(23, [-0.08, 0., 0.]);
        assert_eq!(f32::from_bits(u32_from(&data, 0)), 1.0);
        assert_eq!(f32::from_bits(u32_from(&data, 36)), 7775.92);
        assert_eq!(f32::from_bits(u32_from(&data, 40)), 29.410);
        assert_eq!(u32_from(&data, 48), 23);
        assert_eq!(u32_from(&data, 52) as usize, MODEL.len());
        assert_eq!(&data[60..], MODEL);
    }
}
