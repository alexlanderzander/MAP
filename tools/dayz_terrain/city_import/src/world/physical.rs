use super::{word, Terrain, GRID, MATERIAL_OFFSET, TERRAIN_OFFSET};
use anyhow::{ensure, Context, Result};
use memchr::memmem;
use std::io::Cursor;

const HEADER_BYTES: usize = 37;
const HEIGHT_BYTES: usize = GRID * GRID * 4;
const MATERIAL_GRID: usize = 1024;
const LZO_END: &[u8] = &[0x11, 0, 0];

pub(super) fn check_terrain(terrain: &Terrain, compiled: &[u8]) -> Result<(usize, usize, usize)> {
    let source = &terrain.0;
    let mut native_header = b"OPRW\x20\0\0\x00\x30FNE\x01\0\0\0\0".to_vec();
    native_header.extend_from_slice(&source[4..24]);
    ensure!(
        compiled.starts_with(&native_header),
        "Compiled world grid differs from the Berlin source"
    );

    let (materials, palette) = native_palette(terrain)?;
    let height_end = HEADER_BYTES
        + unique_offset(&compiled[HEADER_BYTES..], &palette)
            .context("Compiled terrain material palette differs from the source")?;
    let height_start = check_material_grid(
        &compiled[..height_end],
        &source[TERRAIN_OFFSET + HEIGHT_BYTES..MATERIAL_OFFSET],
    )?;
    check_height_stream(
        &compiled[height_start..height_end],
        &source[TERRAIN_OFFSET..TERRAIN_OFFSET + HEIGHT_BYTES],
    )?;
    Ok((HEIGHT_BYTES / 4, MATERIAL_GRID * MATERIAL_GRID, materials))
}

fn native_palette(terrain: &Terrain) -> Result<(usize, Vec<u8>)> {
    let source = &terrain.0;
    let end = terrain.object_offset()?;
    let count = word(source, MATERIAL_OFFSET)? as usize;
    let mut palette = source[MATERIAL_OFFSET..MATERIAL_OFFSET + 4].to_vec();
    palette.extend_from_slice(&[0, 0]); // The first native material is empty.
    let mut offset = MATERIAL_OFFSET + 8;
    while offset < end {
        let length = word(source, offset)? as usize;
        let path = source
            .get(offset + 4..offset + 4 + length)
            .context("Truncated source material")?;
        let path = std::str::from_utf8(path)?
            .to_ascii_lowercase()
            .replace('/', "\\");
        ensure!(
            path.ends_with(".rvmat"),
            "Unexpected source material path {path:?}"
        );
        palette.extend_from_slice(path.as_bytes());
        palette.extend_from_slice(&[0, 0]);
        offset += 8 + length;
    }
    Ok((count, palette))
}

fn unique_offset(data: &[u8], pattern: &[u8]) -> Result<usize> {
    let mut matches = memmem::find_iter(data, pattern);
    let start = matches
        .next()
        .context("No matching section in the compiled WRP")?;
    ensure!(
        matches.next().is_none(),
        "Ambiguous section in the compiled WRP"
    );
    Ok(start)
}

fn check_material_grid(compiled: &[u8], expected: &[u8]) -> Result<usize> {
    let mut at = HEADER_BYTES;
    read_tree(compiled, &mut at, &mut |_, _, _, _| Ok(()))?; // Geography.
    read_tree(compiled, &mut at, &mut |_, _, _, _| Ok(()))?; // Sounds.
    let peaks = word(compiled, at)? as usize;
    at += 4 + peaks * 12;
    read_tree(compiled, &mut at, &mut |x, y, side, pair| {
        // The native tree covers 1024 columns of pairs. Its second half is
        // padding. Each pair in the first half covers two adjacent cells.
        if x + side > MATERIAL_GRID / 2 {
            ensure!(
                *pair == [0; 4],
                "Nonempty native material padding at pair column {x}"
            );
        }
        for row in y..y + side {
            for col in x..(x + side).min(MATERIAL_GRID / 2) {
                let offset = 2 * row * MATERIAL_GRID + 4 * col;
                ensure!(
                    expected.get(offset..offset + 4) == Some(pair),
                    "Compiled material differs at cell pair ({col}, {row})"
                );
            }
        }
        Ok(())
    })?;
    Ok(at)
}

fn read_tree(
    data: &[u8],
    at: &mut usize,
    visit: &mut impl FnMut(usize, usize, usize, &[u8; 4]) -> Result<()>,
) -> Result<()> {
    let root = read_bytes::<1>(data, at)?[0];
    match root {
        0 => visit(0, 0, MATERIAL_GRID, read_bytes(data, at)?),
        1 => read_node(data, at, 0, 0, MATERIAL_GRID, visit),
        _ => anyhow::bail!("Invalid OPRW quadtree root flag"),
    }
}

fn read_node(
    data: &[u8],
    at: &mut usize,
    x: usize,
    y: usize,
    side: usize,
    visit: &mut impl FnMut(usize, usize, usize, &[u8; 4]) -> Result<()>,
) -> Result<()> {
    ensure!(side >= 4, "OPRW quadtree is deeper than the material grid");
    let flags = u16::from_le_bytes(*read_bytes(data, at)?);
    let width = side / 4;
    for i in 0..16 {
        let col = x + (i % 4) * width;
        let row = y + (i / 4) * width;
        if flags & (1 << i) != 0 {
            read_node(data, at, col, row, width, visit)?;
        } else {
            visit(col, row, width, read_bytes(data, at)?)?;
        }
    }
    Ok(())
}

fn read_bytes<'a, const N: usize>(data: &'a [u8], at: &mut usize) -> Result<&'a [u8; N]> {
    let value = data.get(*at..*at + N).context("Truncated OPRW grid")?;
    *at += N;
    Ok(value.try_into()?)
}

fn check_height_stream(compiled_prefix: &[u8], expected: &[u8]) -> Result<()> {
    ensure!(
        compiled_prefix.ends_with(LZO_END),
        "Missing LZO terminator before the terrain material palette"
    );
    // In the audited Berlin WRP the initial 16 elevation bytes are emitted
    // literally. Locate those bytes instead of assuming a fixed quadtree size.
    let head = expected.get(..16).context("Truncated source elevations")?;
    for literal in memmem::find_iter(compiled_prefix, head) {
        for start in (literal.saturating_sub(16)..literal).rev() {
            let compressed = &compiled_prefix[start..];
            let mut reader = Cursor::new(compressed);
            if let Ok(elevations) = lzokay_native::decompress_bounded(&mut reader, expected.len()) {
                if reader.position() == compressed.len() as u64 && elevations == expected {
                    return Ok(());
                }
            }
        }
    }
    anyhow::bail!("Could not verify the complete compiled elevation grid against the Berlin source")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn requires_the_entire_elevation_stream_to_match() {
        let heights: Vec<u8> = (0..32).collect();
        let mut compiled = vec![0xA1, 0xA2, 17 + heights.len() as u8];
        compiled.extend_from_slice(&heights);
        compiled.extend_from_slice(LZO_END);
        check_height_stream(&compiled, &heights).unwrap();

        let mut changed = heights.clone();
        changed[31] = 100;
        assert!(check_height_stream(&compiled, &changed).is_err());
        assert!(check_height_stream(&compiled[..compiled.len() - 1], &heights).is_err());
        compiled.extend_from_slice(LZO_END);
        assert!(check_height_stream(&compiled, &heights).is_err());
    }
}
