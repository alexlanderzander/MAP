import assert from 'node:assert/strict';
import test from 'node:test';
import { decodeBuildingShard, intersectsBuilding, makeGroundSampler, planBuildingTiles } from './city-stream.mjs';

test('decodes little endian tile positions and quantized buildings', () => {
  const buffer = new ArrayBuffer(28);
  const view = new DataView(buffer);
  view.setUint32(0, 0x424c4331, false);
  view.setUint16(4, 1, true);
  view.setInt16(6, -1000, true);
  view.setInt16(8, 2000, true);
  view.setUint32(10, 1, true);
  view.setInt16(14, -734, true);
  const tiles = decodeBuildingShard(buffer);
  assert.equal(tiles.size, 1);
  assert.equal(tiles.get('-1000,2000').count, 1);
  assert.equal(tiles.get('-1000,2000').records.getInt16(0, true), -734);
  assert.throws(() => decodeBuildingShard(buffer.slice(0, -1)));
});

test('terrain height follows the two triangles and clamps to the terrain edges', () => {
  const terrain = { x: [-500, 500], z: [-750, 250], width: 2, height: 2 };
  const height = makeGroundSampler(terrain, Float32Array.of(10, 15, 20, 40));
  assert.equal(height(-250, -500), 13.75);
  assert.equal(height(250, 0), 28.75);
  assert.equal(height(1000, 1000), 40);
  assert.equal(height(-5000, 1000), 20);
});

test('oriented proxies detect wall and corner contact in meters', () => {
  const box = { x: 100, z: 0, width: 12, depth: 2, yaw: Math.PI / 2 };
  assert.equal(intersectsBuilding(100, 5, 0.3, box), true);
  assert.equal(intersectsBuilding(101.3, 5, 0.4, box), true);
  assert.equal(intersectsBuilding(101.3, 6.3, 0.4, box), false);
  assert.equal(intersectsBuilding(103, 0, 0.3, box), false);
});

test('keeps the neighboring collision tiles even when the camera looks away', () => {
  const tiles = [
    { id: 'walk', x: -1000, z: 0 }, { id: 'view', x: 1000, z: 0 },
    { id: 'hidden', x: -2000, z: 0 }, { id: 'landscape', x: 5000, z: 0 },
    { id: 'out-of-range', x: 15000, z: 0 },
  ];
  const settings = { nearRadius: 1600, farRadius: 9000, tileLimit: 5, airborne: false,
    visible: tile => !['walk', 'hidden'].includes(tile.id) };
  const compact = plan => plan.map(({ tile, level }) => [tile.id, level]);
  assert.deepEqual(compact(planBuildingTiles(tiles, -250, 0, settings)),
    [['walk', 'near'], ['view', 'near'], ['landscape', 'far']]);
  assert.deepEqual(compact(planBuildingTiles(tiles, -250, 0, { ...settings, airborne: true, tileLimit: 1 })),
    [['view', 'far']]);
});
