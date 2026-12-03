use super::*;
use crate::canopy::{raster::Raster, samples, Sampling};
use serde_json::json;
use std::fmt::Write;
use std::io::Cursor;

fn point(x: f64, z: f64) -> Point {
    [378_000.0 + x, 5_810_000.0 + z]
}

fn rectangle(w: f64, s: f64, e: f64, n: f64) -> [Point; 5] {
    [
        point(w, s),
        point(e, s),
        point(e, n),
        point(w, n),
        point(w, s),
    ]
}

#[test]
fn clearances_respect_polygon_holes_meter_boundaries_and_mask_overlap() {
    let tile = Tile::parse("378_5810").unwrap();
    let mut masks = Masks::default();
    masks
        .buildings
        .add_geometry(
            &json!({
                "type":"Polygon",
                "coordinates":[rectangle(20.0, 20.0, 50.0, 50.0), rectangle(28.0, 28.0, 42.0, 42.0)]
            }),
            tile,
        )
        .unwrap();
    assert!(masks.building(point(22.0, 22.0)));
    assert!(masks.building(point(18.0, 24.0)));
    assert!(!masks.building(point(17.99, 24.0)));
    assert!(masks.building(point(29.5, 35.0)));
    assert!(!masks.building(point(34.0, 34.0)));

    masks.water.add_geometry(&json!({
        "type":"MultiPolygon",
        "coordinates":[[rectangle(60.0, 5.0, 62.0, 25.0)], [rectangle(70.0, 5.0, 80.0, 25.0)]]
    }), tile).unwrap();
    assert!(masks.water(point(65.0 + 5.0, 20.0)));
    assert!(masks.water(point(64.0, 20.0)));
    assert!(!masks.water(point(65.0, 20.0)));

    masks.add_measured(point(63.0, 16.0));
    assert!(masks.measured_near(point(70.0, 16.0)));
    assert!(!masks.measured_near(point(70.01, 16.0)));
    assert!(masks.buildings.add_geometry(&Value::Null, tile).is_err());
}

#[test]
fn only_supported_surplus_crowns_become_repeatable_placements() {
    let tile = Tile::parse("378_5810").unwrap();
    let mut masks = Masks::default();
    masks.add_measured(point(12.0, 3.5));
    masks
        .buildings
        .add_geometry(
            &json!({
                "type":"Polygon","coordinates":[rectangle(18.0, 2.0, 20.0, 4.0)]
            }),
            tile,
        )
        .unwrap();
    masks
        .water
        .add_geometry(
            &json!({
                "type":"Polygon","coordinates":[rectangle(28.0, 2.0, 32.0, 4.0)]
            }),
            tile,
        )
        .unwrap();
    let mut ground = String::new();
    let mut dom = String::new();
    for (index, center) in [3, 11, 19, 27, 35, 43].into_iter().enumerate() {
        for z in 2..=4 {
            for x in center - 1..=center + 1 {
                let [e, n] = tile.point(x, z);
                let highest = x == center && z == 3;
                let elevation = if highest {
                    46
                } else if index == 4 {
                    30
                } else {
                    43
                };
                writeln!(ground, "{e} {n} 30").unwrap();
                writeln!(dom, "{e} {n} {elevation}").unwrap();
            }
        }
    }
    let ground = Raster::read_xyz(Cursor::new(ground), tile).unwrap();
    let dom = Raster::read_xyz(Cursor::new(dom), tile).unwrap();
    let coverage = [378_000.0, 5_810_000.0, 378_039.0, 5_810_007.0];
    let run = || {
        samples(
            tile,
            coverage,
            &dom,
            &ground,
            &masks,
            Sampling::DIAGNOSTIC,
            |_, _| Ok(36.75),
        )
        .unwrap()
    };
    let (placements, counts) = run();
    assert_eq!(counts.grid_cells_in_verified_coverage, 5);
    assert_eq!(counts.near_measured_tree, 1);
    assert_eq!(counts.near_building, 1);
    assert_eq!(counts.near_water, 1);
    assert_eq!(counts.without_supported_canopy, 1);
    assert_eq!(counts.candidates, 1);
    assert_eq!(placements[0].id, "canopy-378000-5810000");
    assert_eq!(placements[0].height, Some(16.0));
    assert_eq!(placements[0].y, 36.75);
    assert_eq!(
        serde_json::to_value(placements).unwrap(),
        serde_json::to_value(run().0).unwrap()
    );
}

#[test]
fn bulk_forest_requires_woodland_even_where_other_canopy_is_supported() {
    let tile = Tile::parse("378_5810").unwrap();
    let mut masks = Masks::default();
    masks
        .add(
            Kind::Woodland,
            &json!({
                "type": "Polygon", "coordinates": [rectangle(0.0, 0.0, 50.0, 25.0)],
            }),
            tile,
        )
        .unwrap();
    masks.add_measured(point(37.5, 12.5));
    let mut ground = String::new();
    let mut dom = String::new();
    for center_x in [12, 37, 62] {
        for z in 11..=13 {
            for x in center_x - 1..=center_x + 1 {
                let [e, n] = tile.point(x, z);
                let elevation = if x == center_x && z == 12 { 46 } else { 43 };
                writeln!(ground, "{e} {n} 30").unwrap();
                writeln!(dom, "{e} {n} {elevation}").unwrap();
            }
        }
    }
    let ground = Raster::read_xyz(Cursor::new(ground), tile).unwrap();
    let dom = Raster::read_xyz(Cursor::new(dom), tile).unwrap();
    let coverage = [378_000.0, 5_810_000.0, 378_075.0, 5_810_025.0];
    let (placements, counts) = samples(
        tile,
        coverage,
        &dom,
        &ground,
        &masks,
        Sampling::FOREST,
        |_, _| Ok(36.75),
    )
    .unwrap();
    assert_eq!(counts.grid_cells_in_verified_coverage, 3);
    assert_eq!(counts.near_measured_tree, 1);
    assert_eq!(counts.outside_woodland, 1);
    assert_eq!(placements.len(), 1);
    assert_eq!(placements[0].id, "canopy-378000-5810000");
    assert_eq!(placements[0].x, 10_012.5);
}

#[test]
fn official_water_geometry_collections_exclude_polygon_and_linear_parts() {
    let tile = Tile::parse("378_5810").unwrap();
    let mut masks = Masks::default();
    masks.add(Kind::Water, &json!({
        "type":"GeometryCollection",
        "geometries":[
            {"type":"Polygon", "coordinates":[rectangle(2.0, 2.0, 8.0, 8.0)]},
            {"type":"LineString", "coordinates":[point(20.0, 10.0), point(40.0, 10.0), point(30.0, 30.0)]}
        ]
    }), tile).unwrap();
    assert!(masks.water(point(4.0, 4.0)));
    assert!(masks.water(point(30.0, 11.5)));
    assert!(!masks.water(point(30.0, 15.0)));
}
