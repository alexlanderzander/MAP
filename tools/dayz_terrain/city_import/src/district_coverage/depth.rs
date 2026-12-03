use super::{open_index, Point, Polygon, Ring};
use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use std::path::Path;

const TABLE: &str = "morphologie_gewaesser_pol";
const SRS_ID: u32 = 25_833;

#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct Counts {
    features: usize,
    classified: usize,
    positive_lower_bound: usize,
    unclassified: usize,
}

pub(super) fn read(path: &Path, mut ingest: impl FnMut(Polygon, bool)) -> Result<Counts> {
    let connection = open_index(path)?;
    let geometry: (String, String, u32, bool, bool) = connection.query_row(
        "SELECT column_name, geometry_type_name, srs_id, z, m
         FROM gpkg_geometry_columns WHERE table_name = ?",
        [TABLE],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
    )?;
    ensure!(
        geometry == ("geom".into(), "MULTIPOLYGON".into(), SRS_ID, false, false),
        "Expected XY EPSG:25833 bathymetry bands in the Berlin GeoPackage"
    );
    let mut statement = connection
        .prepare("SELECT fid, tiefe, geom FROM morphologie_gewaesser_pol ORDER BY fid")?;
    let mut rows = statement.query([])?;
    let mut counts = Counts::default();
    while let Some(row) = rows.next()? {
        let id = row.get::<_, i64>(0)?;
        counts.features += 1;
        let Some(lower_bound) = row.get::<_, Option<String>>(1)? else {
            counts.unclassified += 1;
            continue;
        };
        let lower_bound: f64 = lower_bound
            .parse()
            .with_context(|| format!("Depth band {id}"))?;
        ensure!(
            lower_bound.is_finite() && lower_bound >= 0.0,
            "Invalid depth band {id}"
        );
        let blob = row.get_ref(2)?.as_blob()?;
        let polygons = decode(blob).with_context(|| format!("Reading depth band {id}"))?;
        let positive = lower_bound > 0.0;
        for polygon in polygons {
            ingest(polygon, positive);
        }
        counts.classified += 1;
        counts.positive_lower_bound += usize::from(positive);
    }
    ensure!(counts.classified > 0, "No classified depth bands");
    Ok(counts)
}

#[derive(Clone, Copy)]
enum Endian {
    Big,
    Little,
}

impl Endian {
    fn from_flag(flag: u8) -> Result<Self> {
        match flag {
            0 => Ok(Self::Big),
            1 => Ok(Self::Little),
            _ => bail!("Unknown WKB byte order {flag}"),
        }
    }

    fn u32(self, bytes: [u8; 4]) -> u32 {
        match self {
            Self::Big => u32::from_be_bytes(bytes),
            Self::Little => u32::from_le_bytes(bytes),
        }
    }

    fn f64(self, bytes: [u8; 8]) -> f64 {
        match self {
            Self::Big => f64::from_be_bytes(bytes),
            Self::Little => f64::from_le_bytes(bytes),
        }
    }
}

fn take<const N: usize>(input: &mut &[u8]) -> Result<[u8; N]> {
    let (bytes, rest) = input
        .split_at_checked(N)
        .context("Truncated GeoPackage geometry")?;
    *input = rest;
    Ok(bytes.try_into().expect("Slice has requested length"))
}

fn amount(input: &mut &[u8], order: Endian, least_bytes: usize) -> Result<usize> {
    let count = order.u32(take(input)?) as usize;
    ensure!(
        count > 0 && count <= input.len() / least_bytes,
        "Invalid WKB member count"
    );
    Ok(count)
}

fn read_polygon(input: &mut &[u8], order: Endian) -> Result<Polygon> {
    let mut rings = Vec::new();
    for _ in 0..amount(input, order, 4)? {
        let count = amount(input, order, 16)?;
        let mut ring: Ring = Vec::with_capacity(count);
        for _ in 0..count {
            let point: Point = [order.f64(take(input)?), order.f64(take(input)?)];
            ring.push(point);
        }
        rings.push(ring);
    }
    Polygon::new(rings)
}

fn decode(mut input: &[u8]) -> Result<Vec<Polygon>> {
    let [g, p, version, flags] = take(&mut input)?;
    ensure!(
        [g, p] == *b"GP" && version == 0 && flags & 0xf0 == 0,
        "Invalid GeoPackage header"
    );
    let order = Endian::from_flag(flags & 1)?;
    ensure!(
        order.u32(take(&mut input)?) == SRS_ID,
        "Unexpected GeoPackage geometry CRS"
    );
    let envelope = match (flags >> 1) & 7 {
        0 => 0,
        1 => 32,
        _ => bail!("Unexpected GeoPackage XY envelope"),
    };
    input = input
        .get(envelope..)
        .context("Truncated GeoPackage envelope")?;
    let [flag] = take(&mut input)?;
    let order = Endian::from_flag(flag)?;
    let mut result = Vec::new();
    match order.u32(take(&mut input)?) {
        3 => result.push(read_polygon(&mut input, order)?),
        6 => {
            for _ in 0..amount(&mut input, order, 5)? {
                let [flag] = take(&mut input)?;
                let order = Endian::from_flag(flag)?;
                ensure!(
                    order.u32(take(&mut input)?) == 3,
                    "Expected WKB Polygon member"
                );
                result.push(read_polygon(&mut input, order)?);
            }
        }
        _ => bail!("Expected GeoPackage WKB Polygon or MultiPolygon"),
    }
    ensure!(input.is_empty(), "Trailing GeoPackage WKB data");
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_projected_polygon_and_rejects_bad_headers() {
        let mut blob = b"GP\x00\x02".to_vec();
        blob.extend(SRS_ID.to_be_bytes());
        blob.extend([0; 32]);
        blob.push(1);
        blob.extend(6_u32.to_le_bytes());
        blob.extend(1_u32.to_le_bytes());
        blob.push(0);
        blob.extend(3_u32.to_be_bytes());
        blob.extend(1_u32.to_be_bytes());
        blob.extend(5_u32.to_be_bytes());
        for (x, y) in [
            (368_000.0_f64, 5_796_000.0_f64),
            (368_060.0, 5_796_000.0),
            (368_060.0, 5_796_060.0),
            (368_000.0, 5_796_060.0),
            (368_000.0, 5_796_000.0),
        ] {
            blob.extend(x.to_be_bytes());
            blob.extend(y.to_be_bytes());
        }
        let polygons = decode(&blob).unwrap();
        assert!(polygons[0].contains([368_030.0, 5_796_030.0]));
        assert!(!polygons[0].contains([368_030.0, 5_796_090.0]));
        assert!(decode(&blob[..blob.len() - 1]).is_err());
        blob[7] = 0xff;
        assert!(decode(&blob).is_err());
    }
}
