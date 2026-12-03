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
