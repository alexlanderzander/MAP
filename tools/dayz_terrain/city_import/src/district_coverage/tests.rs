use super::*;
use serde_json::json;

fn ring(w: f64, s: f64, e: f64, n: f64) -> Ring {
    let [x, y] = ORIGIN;
    vec![
        [x + w, y + s],
        [x + e, y + s],
        [x + e, y + n],
        [x + w, y + n],
        [x + w, y + s],
    ]
}

fn rectangle(w: f64, s: f64, e: f64, n: f64) -> Polygon {
    Polygon::new(vec![ring(w, s, e, n)]).unwrap()
}

#[test]
fn assigns_local_footprint_bounds_to_projected_districts() -> Result<()> {
    let connection = Connection::open_in_memory()?;
    connection.execute_batch(
        "CREATE VIRTUAL TABLE tile_bounds USING rtree(id, west, east, south, north);
         INSERT INTO tile_bounds VALUES (1, 10.0, 20.0, 28.0, 32.0),
                                         (2, 70.0, 80.0, 48.0, 52.0),
                                         (3, 124.0, 130.0, 18.0, 22.0);",
    )?;
    let mut districts = PolygonIndex::new();
    districts.insert(rectangle(0.0, 0.0, 60.0, 120.0), 0);
    districts.insert(rectangle(60.0, 0.0, 120.0, 120.0), 1);
    let mut buildings = Vec::new();
    assert_eq!(
        record_indexed_buildings(&connection, ORIGIN, |point| {
            buildings.push((point, districts.hits(point).min()));
        })?,
        3
    );
    buildings.sort_by(|(left, _), (right, _)| left[0].total_cmp(&right[0]));
    let [x, y] = ORIGIN;
    assert_eq!(
        buildings,
        vec![
            ([x + 15.0, y + 30.0], Some(0)),
            ([x + 75.0, y + 50.0], Some(1)),
            ([x + 127.0, y + 20.0], None),
        ]
    );
    Ok(())
}

#[test]
fn deduplicates_water_and_respects_districts_holes_and_depth_classes() {
    let [x, y] = ORIGIN;
    let mut districts = PolygonIndex::new();
    districts.insert(rectangle(0.0, 0.0, 60.0, 120.0), 0);
    districts.insert(rectangle(60.0, 0.0, 120.0, 120.0), 1);
    let mut water = PolygonIndex::new();
    let geometry = json!({
        "type": "MultiPolygon",
        "coordinates": [[ring(0.0, 0.0, 120.0, 120.0), ring(60.0, 60.0, 110.0, 110.0)]],
    });
    for polygon in geometry_polygons(&geometry).unwrap() {
        assert_eq!(polygon.bounds(), [x, y, x + 120.0, y + 120.0]);
        water.insert(polygon, ());
    }
    water.insert(rectangle(0.0, 0.0, 60.0, 120.0), ());
    water.insert(rectangle(120.0, 0.0, 180.0, 120.0), ());
    let mut depth = PolygonIndex::new();
    depth.insert(rectangle(0.0, 0.0, 120.0, 60.0), false);
    depth.insert(rectangle(0.0, 0.0, 60.0, 60.0), true);
    depth.insert(rectangle(60.0, 60.0, 120.0, 120.0), true);

    for offset in PHASES {
        let (city, rows) = sample(&districts, 2, &water, &depth, offset);
        assert_eq!((city.water, city.band, city.positive), (3, 2, 1));
        assert_eq!((rows[0].water, rows[0].band, rows[0].positive), (2, 1, 1));
        assert_eq!((rows[1].water, rows[1].band, rows[1].positive), (1, 1, 0));
    }
}
