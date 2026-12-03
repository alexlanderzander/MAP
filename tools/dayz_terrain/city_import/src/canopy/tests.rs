use super::*;
use std::io::Cursor;

#[test]
fn raster_coordinates_match_across_opposite_xyz_row_orders() {
    let tile = Tile::parse("378_5810").unwrap();
    let ground = Raster::read_xyz(
        Cursor::new(b"378000.500 5810000.500 31.0\r\n378000.500 5810001.500 32.0\r\n"),
        tile,
    )
    .unwrap();
    let dom = Raster::read_xyz(
        Cursor::new(b"378000.50 5810001.50 48.0 \n378000.50 5810000.50 44.0 \n"),
        tile,
    )
    .unwrap();
    assert_eq!(canopy_height(&dom, &ground, 0, 0), 13.0);
    assert_eq!(canopy_height(&dom, &ground, 0, 1), 16.0);
    assert!(canopy_height(&dom, &ground, 1, 1).is_nan());
}

#[test]
fn raster_rejects_bad_grid_duplicate_and_out_of_tile_points() {
    let tile = Tile::parse("378_5810").unwrap();
    for data in [
        "378000 5810000.5 31.0\n",
        "380000.5 5810000.5 31.0\n",
        "378000.5 5810000.5 31.0\n378000.5 5810000.5 31.0\n",
        "378000.5 5810000.5 -9999\n378000.5 5810000.5 31.0\n",
        "378000.5 5810000.5 NaN\n",
        "378000.5 5810000.5 31.0 0\n",
    ] {
        assert!(Raster::read_xyz(Cursor::new(data), tile).is_err(), "{data}");
    }
    let void = Raster::read_xyz(Cursor::new("378000.5 5810000.5 -9999\n"), tile).unwrap();
    assert!(void.height(0, 0).is_nan());
    assert_eq!(void.samples, 0);
    assert!(Tile::parse("377_5810").is_err());
    assert!(Tile::parse("526_5810").is_err());
}

#[test]
fn neighboring_tiles_keep_five_metres_between_sampling_interiors() {
    let west = Tile::parse("378_5810").unwrap();
    let east = Tile::parse("380_5810").unwrap();
    assert_eq!(east.point(2, 2)[0] - west.point(TILE_WIDTH - 3, 2)[0], 5.0);
}
