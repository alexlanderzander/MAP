use super::{cell, Cell, Point, GRID_METRES};
use crate::{
    fetch::{feature_page, Manifest},
    file_in, ORIGIN,
};
use anyhow::{bail, ensure, Context, Result};
use serde::Serialize;
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;

pub(super) const MAX_BUFFER: f64 = 8.0;

#[derive(Default, Serialize)]
pub(super) struct Counts {
    features: usize,
    surface_features: usize,
    non_surface_or_unknown_grade: usize,
    segments: usize,
}

struct Segment {
    from: Point,
    to: Point,
    road: usize,
    width: f64,
}

#[derive(Default)]
pub(super) struct RoadIndex {
    cells: HashMap<Cell, Vec<usize>>,
    segments: Vec<Segment>,
    ids: Vec<String>,
    pub(super) counts: Counts,
}

pub(super) struct Hit<'a> {
    pub(super) id: &'a str,
    pub(super) distance: f64,
    pub(super) width: f64,
}

fn corridor(feature: &Value) -> f64 {
    let properties = &feature["properties"];
    match properties["strassenklasse2"].as_str() {
        Some("AUBA") => MAX_BUFFER,
        Some("FUWE" | "VWEG") => 2.0,
        Some("PARK" | "PLAT" | "PSTR") => 3.0,
        _ => match properties["strassenklasse1"].as_str() {
            Some("I" | "II") => MAX_BUFFER,
            Some("III") => 5.5,
            Some("IV") => 4.5,
            Some("V") => 3.5,
            _ => 5.0,
        },
    }
}

fn road_point(value: &Value) -> Result<Point> {
    let x = value[0].as_f64().context("Missing road easting")?;
    let z = value[1].as_f64().context("Missing road northing")?;
    ensure!(
        (300_000.0..500_000.0).contains(&x) && (5_700_000.0..5_900_000.0).contains(&z),
        "Expected an EPSG:25833 road coordinate"
    );
    Ok([x - ORIGIN[0], z - ORIGIN[1]])
}

impl RoadIndex {
    pub(super) fn read(manifest: &Manifest, directory: &Path) -> Result<Self> {
        manifest.verify_selected(directory, ["roads"])?;
        let data = manifest
            .sources
            .get("roads")
            .context("Missing official road layer")?;
        let [w, s, e, n] = manifest.bounds.0;
        let bbox = format!("bbox={w},{s},{e},{n},urn:ogc:def:crs:EPSG::25833");
        ensure!(
            data.url
                .starts_with("https://gdi.berlin.de/services/wfs/detailnetz?")
                && data
                    .url
                    .split(['?', '&'])
                    .any(|parameter| parameter == bbox)
                && data
                    .url
                    .split(['?', '&'])
                    .any(|parameter| parameter == "typeNames=detailnetz:c_strassenabschnitte"),
            "Official road query does not cover the manifest extent",
        );
        let mut index = Self::default();
        for item in &data.artifacts {
            let page = feature_page(&file_in(directory, &item.path)?)?;
            ensure!(
                page["numberMatched"].as_u64().map(|value| value as usize)
                    == data.expected_features,
                "Road query match count differs in {}",
                item.path,
            );
            let features = page["features"].as_array().unwrap();
            ensure!(
                item.feature_count == Some(features.len()),
                "Road feature count differs in {}",
                item.path
            );
            for feature in features {
                index
                    .add(feature)
                    .with_context(|| format!("Road feature {}", feature["id"]))?;
            }
        }
        ensure!(
            data.expected_features == Some(index.counts.features),
            "Incomplete official road layer"
        );
        Ok(index)
    }

    fn add(&mut self, feature: &Value) -> Result<()> {
        self.counts.features += 1;
        if feature["properties"]["verkehrsebene"].as_i64() != Some(0) {
            self.counts.non_surface_or_unknown_grade += 1;
            return Ok(());
        }
        let width = corridor(feature);
        let id = feature["id"].as_str().context("Missing official road ID")?;
        let road = self.ids.len();
        let geometry = &feature["geometry"];
        let start = self.segments.len();
        match geometry["type"].as_str() {
            Some("LineString") => self.line(&geometry["coordinates"], road, width)?,
            Some("MultiLineString") => {
                for part in geometry["coordinates"]
                    .as_array()
                    .context("Missing MultiLineString coordinates")?
                {
                    self.line(part, road, width)?;
                }
            }
            _ => bail!("A supported surface road needs LineString or MultiLineString geometry"),
        }
        ensure!(
            self.segments.len() > start,
            "Surface road has no usable segment"
        );
        self.ids.push(id.to_owned());
        self.counts.surface_features += 1;
        self.counts.segments = self.segments.len();
        Ok(())
    }

    fn line(&mut self, value: &Value, road: usize, width: f64) -> Result<()> {
        let points = value.as_array().context("Missing LineString coordinates")?;
        ensure!(
            points.len() >= 2,
            "LineString has fewer than two coordinates"
        );
        let mut from = road_point(&points[0])?;
        for point in &points[1..] {
            let to = road_point(point)?;
            if from != to {
                self.segment(Segment {
                    from,
                    to,
                    road,
                    width,
                });
            }
            from = to;
        }
        Ok(())
    }

    fn segment(&mut self, segment: Segment) {
        let current = self.segments.len();
        let [dx, dz] = [
            segment.to[0] - segment.from[0],
            segment.to[1] - segment.from[1],
        ];
        // Index long diagonal segments in chunks so their empty bounding area does
        // not fill the grid. Distance tests use the original segment.
        let pieces = ((dx.hypot(dz) / GRID_METRES).ceil() as usize).max(1);
        let mut from = segment.from;
        for part in 1..=pieces {
            let t = part as f64 / pieces as f64;
            let to = [segment.from[0] + dx * t, segment.from[1] + dz * t];
            let low = cell([
                from[0].min(to[0]) - segment.width,
                from[1].min(to[1]) - segment.width,
            ]);
            let high = cell([
                from[0].max(to[0]) + segment.width,
                from[1].max(to[1]) + segment.width,
            ]);
            for x in low.0..=high.0 {
                for z in low.1..=high.1 {
                    let ids = self.cells.entry((x, z)).or_default();
                    if ids.last() != Some(&current) {
                        ids.push(current);
                    }
                }
            }
            from = to;
        }
        self.segments.push(segment);
    }

    pub(super) fn near(&self, point: Point) -> Option<Hit<'_>> {
        self.cells
            .get(&cell(point))?
            .iter()
            .filter_map(|&id| {
                let segment = &self.segments[id];
                let [x, z] = [point[0] - segment.from[0], point[1] - segment.from[1]];
                let [dx, dz] = [
                    segment.to[0] - segment.from[0],
                    segment.to[1] - segment.from[1],
                ];
                let t = ((x * dx + z * dz) / (dx * dx + dz * dz)).clamp(0.0, 1.0);
                let distance_squared = (x - dx * t).powi(2) + (z - dz * t).powi(2);
                (distance_squared <= segment.width.powi(2)).then_some((distance_squared, segment))
            })
            .min_by(|a, b| {
                a.0.total_cmp(&b.0)
                    .then_with(|| self.ids[a.1.road].cmp(&self.ids[b.1.road]))
            })
            .map(|(distance, segment)| Hit {
                id: &self.ids[segment.road],
                distance: distance.sqrt(),
                width: segment.width,
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn surface_corridors_follow_long_diagonals_and_skip_tunnels() {
        let feature = |id, grade, east| {
            json!({
                "id": id, "properties": {"strassenklasse1":"II", "verkehrsebene":grade},
                "geometry": {"type":"LineString", "coordinates":[[east, 5796000], [east + 1000, 5797000]]},
            })
        };
        let mut roads = RoadIndex::default();
        roads.add(&feature("surface", 0, 368000)).unwrap();
        roads.add(&feature("tunnel", -1, 369000)).unwrap();
        let hit = roads.near([502.0, 500.0]).unwrap();
        assert_eq!(hit.id, "surface");
        assert_eq!(hit.width, 8.0);
        assert!((hit.distance - 2f64.sqrt()).abs() < 1e-10);
        assert!(roads.near([500.0, 520.0]).is_none());
        assert!(roads.near([1502.0, 500.0]).is_none());
    }
}
