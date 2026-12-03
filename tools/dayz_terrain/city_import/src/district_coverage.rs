use crate::{fetch, file_in, write_json, Bounds, CRS, ORIGIN};
use anyhow::{bail, ensure, Context, Result};
use rusqlite::{Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, HashMap};
use std::path::Path;

mod depth;

const WATER: [&str; 4] = [
    "alkis-AX_Fliessgewaesser-epsg25833.geojson",
    "alkis-AX_StehendesGewaesser-epsg25833.geojson",
    "alkis-AX_Hafenbecken-epsg25833.geojson",
    "alkis-untergeordnete-gewaesser-epsg25833.geojson",
];
const WFS: [&str; 3] = ["districts", "roads", "structures"];
const CELL: f64 = 512.0;
const STEP: f64 = 60.0;
const PHASES: [f64; 2] = [30.0, 15.0];
type Point = [f64; 2];
type Ring = Vec<Point>;
type District = (String, String);

#[derive(Clone, Copy, Default, Serialize)]
#[serde(rename_all = "camelCase")]
struct Counts {
    building_footprints: usize,
    road_segments: usize,
    transport_structures: usize,
}

#[derive(Clone, Copy, Default)]
struct Samples {
    water: u64,
    band: u64,
    positive: u64,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct PhaseResult {
    offset_m: f64,
    open_water_cells: u64,
    mapped_depth_band_cells: u64,
    positive_lower_depth_band_cells: u64,
    open_water_km2: f64,
    mapped_depth_band_km2: f64,
    positive_lower_depth_band_km2: f64,
    mapped_depth_band_percent: Option<f64>,
    positive_lower_depth_band_percent: Option<f64>,
}

impl Samples {
    fn finish(self, offset_m: f64) -> PhaseResult {
        let area = STEP * STEP / 1_000_000.0;
        let percent = |count| (self.water != 0).then(|| 100.0 * count as f64 / self.water as f64);
        PhaseResult {
            offset_m,
            open_water_cells: self.water,
            mapped_depth_band_cells: self.band,
            positive_lower_depth_band_cells: self.positive,
            open_water_km2: self.water as f64 * area,
            mapped_depth_band_km2: self.band as f64 * area,
            positive_lower_depth_band_km2: self.positive as f64 * area,
            mapped_depth_band_percent: percent(self.band),
            positive_lower_depth_band_percent: percent(self.positive),
        }
    }

    fn observe(&mut self, depth: Option<bool>) {
        self.water += 1;
        self.band += u64::from(depth.is_some());
        self.positive += u64::from(depth == Some(true));
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct DistrictResult {
    id: String,
    name: String,
    sources: Counts,
    water_samples: Vec<PhaseResult>,
}

#[derive(Clone, Copy)]
struct Extent([f64; 4]);

impl Extent {
    fn from_point([x, y]: Point) -> Self {
        Self([x, y, x, y])
    }

    fn include(&mut self, [x, y]: Point) {
        let [w, s, e, n] = &mut self.0;
        *w = w.min(x);
        *s = s.min(y);
        *e = e.max(x);
        *n = n.max(y);
    }

    fn center(self) -> Point {
        let [w, s, e, n] = self.0;
        [(w + e) / 2.0, (s + n) / 2.0]
    }

    fn contains(self, [x, y]: Point) -> bool {
        let [w, s, e, n] = self.0;
        w <= x && x <= e && s <= y && y <= n
    }
}

pub(crate) struct Polygon {
    extent: Extent,
    rings: Vec<Ring>,
}

impl Polygon {
    fn new(rings: Vec<Ring>) -> Result<Self> {
        let exterior = rings.first().context("Polygon without an exterior ring")?;
        let mut extent = Extent::from_point(*exterior.first().context("Empty exterior ring")?);
        for ring in &rings {
            ensure!(
                ring.len() >= 4 && ring.first() == ring.last(),
                "Unclosed or short polygon ring"
            );
            for &[x, y] in ring {
                ensure!(
                    (300_000.0..=500_000.0).contains(&x)
                        && (5_700_000.0..=5_900_000.0).contains(&y),
                    "Polygon coordinate outside the Berlin EPSG:25833 region"
                );
            }
        }
        for &point in exterior {
            extent.include(point);
        }
        Ok(Self { extent, rings })
    }

    pub(crate) fn bounds(&self) -> [f64; 4] {
        self.extent.0
    }

    pub(crate) fn contains(&self, point: Point) -> bool {
        self.extent.contains(point)
            && inside_ring(point, &self.rings[0])
            && !self.rings[1..].iter().any(|ring| inside_ring(point, ring))
    }
}

fn inside_ring([x, y]: Point, ring: &Ring) -> bool {
    let mut inside = false;
    for pair in ring.windows(2) {
        let [x1, y1] = pair[0];
        let [x2, y2] = pair[1];
        if (y1 > y) != (y2 > y) && x < x1 + (x2 - x1) * (y - y1) / (y2 - y1) {
            inside = !inside;
        }
    }
    inside
}

struct PolygonIndex<T> {
    polygons: Vec<(Polygon, T)>,
    buckets: HashMap<[i32; 2], Vec<usize>>,
}

impl<T: Copy> PolygonIndex<T> {
    fn new() -> Self {
        Self {
            polygons: Vec::new(),
            buckets: HashMap::new(),
        }
    }

    fn key(point: Point) -> [i32; 2] {
        point.map(|coordinate| (coordinate / CELL).floor() as i32)
    }

    fn insert(&mut self, polygon: Polygon, value: T) {
        let [w, s, e, n] = polygon.extent.0;
        let [w, s] = Self::key([w, s]);
        let [e, n] = Self::key([e, n]);
        let index = self.polygons.len();
        for x in w..=e {
            for y in s..=n {
                self.buckets.entry([x, y]).or_default().push(index);
            }
        }
        self.polygons.push((polygon, value));
    }

    fn hits(&self, point: Point) -> impl Iterator<Item = T> + '_ {
        self.buckets
            .get(&Self::key(point))
            .into_iter()
            .flatten()
            .filter_map(move |&i| {
                let (polygon, value) = &self.polygons[i];
                polygon.contains(point).then_some(*value)
            })
    }
}

fn point(coordinates: &Value) -> Result<Point> {
    let x = coordinates[0].as_f64().context("Missing easting")?;
    let y = coordinates[1].as_f64().context("Missing northing")?;
    Ok([x, y])
}

fn polygons(geometry: &Value, mut add: impl FnMut(Polygon)) -> Result<()> {
    let coordinates = &geometry["coordinates"];
    let parts: &[Value] = match geometry["type"].as_str() {
        Some("Polygon") => std::slice::from_ref(coordinates),
        Some("MultiPolygon") => coordinates.as_array().context("Missing MultiPolygon")?,
        _ => return Ok(()),
    };
    for part in parts {
        let rings = part
            .as_array()
            .context("Missing polygon rings")?
            .iter()
            .map(|ring| {
                ring.as_array()
                    .context("Missing ring coordinates")?
                    .iter()
                    .map(point)
                    .collect::<Result<Ring>>()
            })
            .collect::<Result<Vec<_>>>()?;
        add(Polygon::new(rings)?);
    }
    Ok(())
}

pub(crate) fn geometry_polygons(geometry: &Value) -> Result<Vec<Polygon>> {
    let mut result = Vec::new();
    polygons(geometry, |polygon| result.push(polygon))?;
    Ok(result)
}

fn line_center(geometry: &Value) -> Result<Option<Point>> {
    let coordinates = &geometry["coordinates"];
    let lines: &[Value] = match geometry["type"].as_str() {
        Some("LineString") => std::slice::from_ref(coordinates),
        Some("MultiLineString") => coordinates.as_array().context("Missing MultiLineString")?,
        None if geometry.is_null() => return Ok(None),
        _ => bail!("Unexpected Detailnetz geometry type: {}", geometry["type"]),
    };
    let mut bounds: Option<Extent> = None;
    for line in lines {
        for coordinate in line.as_array().context("Missing line coordinates")? {
            let coordinate = point(coordinate)?;
            bounds
                .get_or_insert_with(|| Extent::from_point(coordinate))
                .include(coordinate);
        }
    }
    Ok(bounds.map(Extent::center))
}

fn for_each_feature(
    manifest: &fetch::Manifest,
    cache: &Path,
    layer: &str,
    mut read: impl FnMut(&Value) -> Result<()>,
) -> Result<()> {
    for artifact in &manifest.sources[layer].artifacts {
        let page = fetch::feature_page(&file_in(cache, &artifact.path)?)?;
        let features = page["features"].as_array().context("Expected features")?;
        ensure!(
            Some(features.len()) == artifact.feature_count,
            "Page feature count changed"
        );
        for feature in features {
            read(feature).with_context(|| format!("{layer} feature {}", feature["id"]))?;
        }
    }
    Ok(())
}

fn sample(
    districts: &PolygonIndex<usize>,
    district_count: usize,
    water: &PolygonIndex<()>,
    depth: &PolygonIndex<bool>,
    offset: f64,
) -> (Samples, Vec<Samples>) {
    let mut city = Samples::default();
    let mut rows = vec![Samples::default(); district_count];
    let [w, s, e, n] = Bounds::entire_world().0;
    let [origin_x, origin_y] = ORIGIN;
    let index =
        |coordinate: f64, origin: f64| ((coordinate - origin - offset) / STEP).ceil() as i32;
    for i in index(w, origin_x)..index(e, origin_x) {
        for j in index(s, origin_y)..index(n, origin_y) {
            let point = [
                origin_x + f64::from(i) * STEP + offset,
                origin_y + f64::from(j) * STEP + offset,
            ];
            if water.hits(point).next().is_none() {
                continue;
            }
            if let Some(owner) = districts.hits(point).min() {
                let band = depth.hits(point).max();
                city.observe(band);
                rows[owner].observe(band);
            }
        }
    }
    (city, rows)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct FootprintInput {
    format: String,
    version: u8,
    crs: String,
    bounds: [f64; 4],
    origin: Point,
    expected_features: usize,
    source_manifest_sha256: String,
}

#[derive(Deserialize)]
struct FootprintReceipt {
    input: FootprintInput,
    counts: FootprintCounts,
    file: String,
    sha256: String,
    bytes: u64,
}

#[derive(Deserialize)]
struct FootprintCounts {
    features: usize,
    valid: usize,
    invalid: usize,
    missing: usize,
}

fn open_index(path: &Path) -> Result<Connection> {
    Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .with_context(|| format!("Opening read-only index {}", path.display()))
}

fn record_indexed_buildings(
    connection: &Connection,
    [origin_x, origin_y]: Point,
    mut record: impl FnMut(Point),
) -> Result<usize> {
    let mut statement = connection.prepare("SELECT west, south, east, north FROM tile_bounds")?;
    let mut rows = statement.query([])?;
    let mut counted = 0;
    while let Some(row) = rows.next()? {
        let local = Extent([row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?]);
        let [x, y] = local.center();
        // The R-tree stores bounds relative to the verified Berlin origin.
        record([x + origin_x, y + origin_y]);
        counted += 1;
    }
    Ok(counted)
}

fn count_buildings(
    directory: &Path,
    record: impl FnMut(Point),
    hashes: &mut BTreeMap<String, String>,
) -> Result<FootprintCounts> {
    let receipt_path = directory.join("footprint-index.json");
    let receipt: FootprintReceipt = crate::read_json(&receipt_path)?;
    let input = receipt.input;
    ensure!(
        input.format == "riffy-berlin-alkis-footprints"
            && input.version == 1
            && input.crs == CRS
            && input.origin == ORIGIN
            && input.bounds == Bounds::entire_world().0,
        "Expected citywide ALKIS footprint index in the Berlin coordinate frame"
    );
    let counts = receipt.counts;
    ensure!(
        counts.features == input.expected_features
            && counts.valid + counts.invalid + counts.missing == counts.features,
        "Incomplete ALKIS footprint receipt"
    );
    let database = file_in(directory, &receipt.file)?;
    ensure!(
        database.metadata()?.len() == receipt.bytes && fetch::sha(&database)? == receipt.sha256,
        "ALKIS footprint index checksum or size changed"
    );
    let connection = open_index(&database)?;
    let counted = record_indexed_buildings(&connection, input.origin, record)?;
    ensure!(
        counted == counts.valid,
        "Unexpected number of indexed ALKIS footprints"
    );
    hashes.insert("footprintIndex".into(), receipt.sha256);
    hashes.insert("footprintIndexReceipt".into(), fetch::sha(&receipt_path)?);
    hashes.insert("alkisSourceManifest".into(), input.source_manifest_sha256);
    Ok(counts)
}

pub fn export(
    source_manifest: &Path,
    footprint_index_dir: &Path,
    hydrology_dir: &Path,
    depth_bands: &Path,
    output: &Path,
) -> Result<()> {
    ensure!(!output.exists(), "Coverage output already exists");
    let (manifest, cache) = fetch::Manifest::load(source_manifest)?;
    ensure!(
        manifest.bounds.0 == Bounds::entire_world().0,
        "Expected citywide source manifest"
    );
    manifest.verify_selected(&cache, WFS)?;
    let mut hashes = BTreeMap::from([("sourceManifest".into(), fetch::sha(source_manifest)?)]);
    let mut districts = PolygonIndex::new();
    let mut identities: Vec<District> = Vec::new();
    for_each_feature(&manifest, &cache, "districts", |feature| {
        let id = feature["properties"]["name"]
            .as_str()
            .context("Missing district ID")?;
        let name = feature["properties"]["namgem"]
            .as_str()
            .context("Missing district name")?;
        ensure!(
            !identities.iter().any(|(old, _)| old == id),
            "Repeated district {id}"
        );
        let before = districts.polygons.len();
        polygons(&feature["geometry"], |polygon| {
            districts.insert(polygon, identities.len())
        })?;
        ensure!(
            districts.polygons.len() > before,
            "Missing district polygon"
        );
        identities.push((id.into(), name.into()));
        Ok(())
    })?;
    ensure!(
        identities.len() == 12,
        "Expected all twelve Berlin districts"
    );

    let mut water = PolygonIndex::new();
    for name in WATER {
        let path = hydrology_dir.join(name);
        let data = fetch::feature_page(&path)?;
        let before = water.polygons.len();
        for feature in data["features"]
            .as_array()
            .context("Expected water features")?
        {
            polygons(&feature["geometry"], |polygon| water.insert(polygon, ()))
                .with_context(|| format!("{name} feature {}", feature["id"]))?;
        }
        ensure!(
            water.polygons.len() > before,
            "No open-water polygons in {name}"
        );
        hashes.insert(name.into(), fetch::sha(&path)?);
    }
    let mut depth = PolygonIndex::new();
    let depth_rows = depth::read(depth_bands, |polygon, positive| {
        depth.insert(polygon, positive)
    })?;
    hashes.insert("depthBandsGeoPackage".into(), fetch::sha(depth_bands)?);

    let mut counts = vec![Counts::default(); identities.len()];
    let mut unmatched = Counts::default();
    let mut totals = Counts::default();
    let mut record = |position: Option<Point>, field: fn(&mut Counts) -> &mut usize| {
        *field(&mut totals) += 1;
        let district = position.and_then(|point| districts.hits(point).min());
        *field(district.map_or(&mut unmatched, |index| &mut counts[index])) += 1;
    };
    let footprints = count_buildings(
        footprint_index_dir,
        |position| record(Some(position), |count| &mut count.building_footprints),
        &mut hashes,
    )?;
    for_each_feature(&manifest, &cache, "roads", |feature| {
        record(line_center(&feature["geometry"])?, |count| {
            &mut count.road_segments
        });
        Ok(())
    })?;
    for_each_feature(&manifest, &cache, "structures", |feature| {
        record(line_center(&feature["geometry"])?, |count| {
            &mut count.transport_structures
        });
        Ok(())
    })?;
    let mut rows: Vec<_> = identities
        .into_iter()
        .zip(counts)
        .map(|((id, name), sources)| DistrictResult {
            id,
            name,
            sources,
            water_samples: Vec::with_capacity(PHASES.len()),
        })
        .collect();
    let city: Vec<_> = PHASES
        .iter()
        .map(|&offset| {
            let (total, samples) = sample(&districts, rows.len(), &water, &depth, offset);
            for (row, measurement) in rows.iter_mut().zip(samples) {
                row.water_samples.push(measurement.finish(offset));
            }
            total.finish(offset)
        })
        .collect();
    rows.sort_unstable_by(|a, b| a.id.cmp(&b.id));

    write_json(
        output,
        &serde_json::json!({
            "schema": "riffy-berlin-district-source-coverage-v1",
            "crs": CRS,
            "gridOrigin": ORIGIN,
            "sampleStepM": STEP,
            "waterMethod": "Two offset point grids in the union of the four supplied ALKIS open-water layers, clipped to districts. Samples deduplicated; narrow reaches can be missed. Depth is categorical coverage, not point surveys or native swimming.",
            "sourceAttribution": "Counts geometry-bearing ALKIS footprints and Detailnetz road/structure features once by bounding-box midpoint. Roads and structures may originate outside Berlin; unmatched rows are visible. Counts concern supplied inputs, not placed assets.",
            "sourceSha256": hashes,
            "footprintRows": {"input": footprints.features, "valid": footprints.valid, "invalid": footprints.invalid, "missing": footprints.missing},
            "depthBandRows": depth_rows,
            "sourceTotals": totals,
            "unassignedToDistricts": unmatched,
            "cityWaterSamples": city,
            "districts": rows,
        }),
    )
}

#[cfg(test)]
mod tests;
