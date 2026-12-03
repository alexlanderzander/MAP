use super::{Tile, MEASURED_CLEARANCE, STRUCTURE_CLEARANCE};
use crate::{
    fetch::{feature_page, Manifest},
    file_in,
};
use anyhow::{ensure, Context, Result};
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;

pub(super) const LAYERS: [&str; 4] = ["buildings", "water", "street_trees", "park_trees"];
const CELL: f64 = 64.0;
type Cell = (i32, i32);
pub(super) type Point = [f64; 2];
type Ring = Vec<Point>;

struct Polygon {
    rings: Vec<Ring>,
    bounds: [f64; 4],
}

#[derive(Default)]
struct Polygons {
    shapes: Vec<Polygon>,
    cells: HashMap<Cell, Vec<usize>>,
}

#[derive(Default)]
pub(super) struct Masks {
    buildings: Polygons,
    water: Polygons,
    measured: HashMap<Cell, Vec<Point>>,
    pub(super) measured_missing_geometry: usize,
}

impl Masks {
    pub(super) fn from_sources(manifest: &Manifest, directory: &Path, tile: Tile) -> Result<Self> {
        manifest.verify_selected(directory, LAYERS)?;
        let mut masks = Self::default();
        for layer in LAYERS {
            for item in &manifest.sources[layer].artifacts {
                let page = feature_page(&file_in(directory, &item.path)?)?;
                for feature in page["features"].as_array().unwrap() {
                    let geometry = &feature["geometry"];
                    let id = &feature["id"];
                    match layer {
                        "buildings" => masks
                            .buildings
                            .add_geometry(geometry, tile)
                            .with_context(|| format!("Building footprint {id}"))?,
                        "water" => masks
                            .water
                            .add_geometry(geometry, tile)
                            .with_context(|| format!("Water footprint {id}"))?,
                        _ if geometry.is_null() => masks.measured_missing_geometry += 1,
                        _ => {
                            ensure!(
                                geometry["type"] == "Point",
                                "Expected measured tree Point for {id}"
                            );
                            let point = parse_point(&geometry["coordinates"])?;
                            if in_bounds(point, tile.bounds(MEASURED_CLEARANCE)) {
                                masks.add_measured(point);
                            }
                        }
                    }
                }
            }
        }
        Ok(masks)
    }

    pub(super) fn building(&self, point: Point) -> bool {
        self.buildings.excludes(point)
    }

    pub(super) fn water(&self, point: Point) -> bool {
        self.water.excludes(point)
    }

    pub(super) fn measured_near(&self, point: Point) -> bool {
        let [x, z] = point;
        keys([
            x - MEASURED_CLEARANCE,
            z - MEASURED_CLEARANCE,
            x + MEASURED_CLEARANCE,
            z + MEASURED_CLEARANCE,
        ])
        .any(|cell| {
            self.measured.get(&cell).is_some_and(|points| {
                points.iter().any(|tree| {
                    (point[0] - tree[0]).powi(2) + (point[1] - tree[1]).powi(2)
                        <= MEASURED_CLEARANCE.powi(2)
                })
            })
        })
    }

    fn add_measured(&mut self, point: Point) {
        self.measured.entry(cell(point)).or_default().push(point);
    }
}

impl Polygons {
    fn add_geometry(&mut self, geometry: &Value, tile: Tile) -> Result<()> {
        let coordinates = &geometry["coordinates"];
        match geometry["type"].as_str() {
            Some("Polygon") => self.add_polygon(coordinates, tile),
            Some("MultiPolygon") => {
                let polygons = coordinates
                    .as_array()
                    .context("Missing MultiPolygon coordinates")?;
                ensure!(!polygons.is_empty(), "Empty MultiPolygon");
                for polygon in polygons {
                    self.add_polygon(polygon, tile)?;
                }
                Ok(())
            }
            _ => anyhow::bail!("Expected Polygon or MultiPolygon"),
        }
    }

    fn add_polygon(&mut self, polygon: &Value, tile: Tile) -> Result<()> {
        let rings = polygon.as_array().context("Missing Polygon coordinates")?;
        ensure!(!rings.is_empty(), "Empty Polygon");
        let rings = rings
            .iter()
            .map(|ring| -> Result<Ring> {
                let points = ring
                    .as_array()
                    .context("Missing Polygon ring coordinates")?;
                let points = points.iter().map(parse_point).collect::<Result<Vec<_>>>()?;
                ensure!(
                    points.len() >= 4 && points.first() == points.last(),
                    "Invalid unclosed Polygon ring"
                );
                Ok(points)
            })
            .collect::<Result<Vec<_>>>()?;

        let mut bounds = [
            f64::INFINITY,
            f64::INFINITY,
            f64::NEG_INFINITY,
            f64::NEG_INFINITY,
        ];
        for &[x, z] in &rings[0] {
            bounds[0] = bounds[0].min(x - STRUCTURE_CLEARANCE);
            bounds[1] = bounds[1].min(z - STRUCTURE_CLEARANCE);
            bounds[2] = bounds[2].max(x + STRUCTURE_CLEARANCE);
            bounds[3] = bounds[3].max(z + STRUCTURE_CLEARANCE);
        }
        let [tile_w, tile_s, tile_e, tile_n] = tile.bounds(0.0);
        let overlap = [
            bounds[0].max(tile_w),
            bounds[1].max(tile_s),
            bounds[2].min(tile_e),
            bounds[3].min(tile_n),
        ];
        if overlap[0] <= overlap[2] && overlap[1] <= overlap[3] {
            for cell in keys(overlap) {
                self.cells.entry(cell).or_default().push(self.shapes.len());
            }
            self.shapes.push(Polygon { rings, bounds });
        }
        Ok(())
    }

    fn excludes(&self, point: Point) -> bool {
        self.cells.get(&cell(point)).is_some_and(|ids| {
            ids.iter().any(|&id| {
                let polygon = &self.shapes[id];
                if !in_bounds(point, polygon.bounds) {
                    return false;
                }
                let in_footprint = inside(point, &polygon.rings[0])
                    && !polygon.rings[1..].iter().any(|ring| inside(point, ring));
                in_footprint
                    || polygon.rings.iter().any(|ring| {
                        ring.windows(2).any(|edge| {
                            distance_squared(point, edge[0], edge[1]) <= STRUCTURE_CLEARANCE.powi(2)
                        })
                    })
            })
        })
    }
}

fn parse_point(value: &Value) -> Result<Point> {
    let point = [
        value[0].as_f64().context("Missing EPSG:25833 easting")?,
        value[1].as_f64().context("Missing EPSG:25833 northing")?,
    ];
    let [x, z] = point;
    ensure!(
        (300_000.0..500_000.0).contains(&x) && (5_700_000.0..5_900_000.0).contains(&z),
        "Vector geometry lies outside the Berlin EPSG:25833 area"
    );
    Ok(point)
}

fn inside([x, z]: Point, ring: &[Point]) -> bool {
    let mut interior = false;
    for edge in ring.windows(2) {
        let [ax, az] = edge[0];
        let [bx, bz] = edge[1];
        if (az > z) != (bz > z) && x < (bx - ax) * (z - az) / (bz - az) + ax {
            interior = !interior;
        }
    }
    interior
}

fn distance_squared(point: Point, from: Point, to: Point) -> f64 {
    let [dx, dz] = [to[0] - from[0], to[1] - from[1]];
    let [px, pz] = [point[0] - from[0], point[1] - from[1]];
    let len = dx.powi(2) + dz.powi(2);
    let t = if len == 0.0 {
        0.0
    } else {
        ((dx * px + dz * pz) / len).clamp(0.0, 1.0)
    };
    (px - t * dx).powi(2) + (pz - t * dz).powi(2)
}

pub(super) fn in_bounds([x, z]: Point, [w, s, e, n]: [f64; 4]) -> bool {
    (w..=e).contains(&x) && (s..=n).contains(&z)
}

fn cell([x, z]: Point) -> Cell {
    ((x / CELL).floor() as i32, (z / CELL).floor() as i32)
}

fn keys([w, s, e, n]: [f64; 4]) -> impl Iterator<Item = Cell> {
    let (xmin, zmin) = cell([w, s]);
    let (xmax, zmax) = cell([e, n]);
    (xmin..=xmax).flat_map(move |x| (zmin..=zmax).map(move |z| (x, z)))
}

#[cfg(test)]
mod tests;
