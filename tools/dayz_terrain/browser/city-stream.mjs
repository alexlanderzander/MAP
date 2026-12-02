const RECORD_BYTES = 14;
const CELL_SIZE = 25;
const UPDATE_INTERVAL_MS = 160;
const RETRY_DELAY_MS = 5000;
const DEFAULT_BUDGET = { tiles: 96, instances: 65_000, requests: 4, cacheBytes: 12 * 1024 ** 2 };

const tileKey = (x, z) => `${x},${z}`;

export function decodeBuildingShard(buffer) {
  const view = new DataView(buffer);
  if (view.byteLength < 6 || view.getUint32(0, false) !== 0x424c4331) {
    throw new Error('Ungültige Berliner Gebäudedaten');
  }
  const tileCount = view.getUint16(4, true);
  const tiles = new Map();
  let offset = 6;
  for (let tile = 0; tile < tileCount; tile++) {
    const x = view.getInt16(offset, true);
    const z = view.getInt16(offset + 2, true);
    const count = view.getUint32(offset + 4, true);
    offset += 8;
    const key = tileKey(x, z);
    if (count > Math.floor((buffer.byteLength - offset) / RECORD_BYTES) || tiles.has(key)) {
      throw new Error('Beschädigte Berliner Gebäudekachel');
    }
    const records = new DataView(buffer, offset, count * RECORD_BYTES);
    tiles.set(key, { records, count });
    offset += count * RECORD_BYTES;
  }
  if (offset !== buffer.byteLength) throw new Error('Unerwartete Gebäudedaten');
  return tiles;
}

function readBox(records, index, box) {
  const offset = index * RECORD_BYTES;
  box.x = records.getInt16(offset, true) / 10;
  box.z = records.getInt16(offset + 2, true) / 10;
  box.width = records.getInt16(offset + 4, true) / 10;
  box.depth = records.getInt16(offset + 6, true) / 10;
  box.base = records.getInt16(offset + 8, true) / 10;
  box.height = records.getInt16(offset + 10, true) / 10;
  box.yaw = records.getInt16(offset + 12, true) * Math.PI / 32767;
  return box;
}

function axisPosition(axis, value) {
  let left = 0;
  let right = axis.length - 1;
  if (value <= axis[left]) return [left, 0];
  if (value >= axis[right]) return [right - 1, 1];
  while (left + 1 < right) {
    const middle = Math.floor((left + right) / 2);
    if (axis[middle] <= value) left = middle;
    else right = middle;
  }
  return [left, (value - axis[left]) / (axis[right] - axis[left])];
}

export function makeGroundSampler(terrain, heights) {
  if (heights.length !== terrain.width * terrain.height || terrain.x.length !== terrain.width
      || terrain.z.length !== terrain.height || terrain.width < 2 || terrain.height < 2) {
    throw new Error('Ungültiges Berliner Höhenraster');
  }
  return (x, z) => {
    const [col, u] = axisPosition(terrain.x, x);
    const [row, v] = axisPosition(terrain.z, z);
    const i = row * terrain.width + col;
    const a = heights[i];
    const b = heights[i + 1];
    const c = heights[i + terrain.width];
    const d = heights[i + terrain.width + 1];
    return u + v <= 1 ? a + (b - a) * u + (c - a) * v
      : d + (c - d) * (1 - u) + (b - d) * (1 - v);
  };
}

export function intersectsBuilding(x, z, radius, box) {
  const cosine = Math.cos(box.yaw);
  const sine = Math.sin(box.yaw);
  const dx = x - box.x;
  const dz = z - box.z;
  const u = Math.max(0, Math.abs(dx * cosine + dz * sine) - box.width / 2);
  const v = Math.max(0, Math.abs(-dx * sine + dz * cosine) - box.depth / 2);
  return u * u + v * v <= radius * radius;
}

export function planBuildingTiles(tiles, x, z, { nearRadius, farRadius, airborne, visible, tileLimit }) {
  const plan = [];
  for (const tile of tiles) {
    const dx = Math.max(0, Math.abs(tile.x - x) - 500);
    const dz = Math.max(0, Math.abs(tile.z - z) - 500);
    const distance = Math.hypot(dx, dz);
    const level = distance < nearRadius && !airborne ? 'near' : 'far';
    if (distance > farRadius || (!(level === 'near' && distance < 275) && !visible(tile))) continue;
    plan.push({ tile, level, distance });
  }
  plan.sort((a, b) => a.distance - b.distance || a.tile.id.localeCompare(b.tile.id));
  return plan.slice(0, tileLimit);
}

function mountTerrain(THREE, group, terrain, heights, texture, gap) {
  const [west, north, east, south] = terrain.bounds;
  const material = new THREE.MeshLambertMaterial({ map: texture });
  const geometries = [];
  const patchSize = 32;
  let faces = 0;
  for (let row = 0; row < terrain.height - 1; row += patchSize) {
    for (let col = 0; col < terrain.width - 1; col += patchSize) {
      const di = Math.min(patchSize, terrain.width - 1 - col);
      const dj = Math.min(patchSize, terrain.height - 1 - row);
      const offset = di + 1;
      const indices = [];
      for (let j = 0; j < dj; j++) {
        for (let i = 0; i < di; i++) {
          if (gap && terrain.x[col + i] >= gap[0] && terrain.x[col + i + 1] <= gap[2]
              && terrain.z[row + j] >= gap[1] && terrain.z[row + j + 1] <= gap[3]) continue;
          const a = j * offset + i;
          indices.push(a, a + offset, a + 1, a + 1, a + offset, a + offset + 1);
        }
      }
      if (indices.length === 0) continue;
      const positions = [];
      const uv = [];
      for (let j = 0; j <= dj; j++) {
        for (let i = 0; i <= di; i++) {
          const x = terrain.x[col + i];
          const z = terrain.z[row + j];
          positions.push(x, heights[(row + j) * terrain.width + col + i], z);
          uv.push((x - west) / (east - west), 1 - (z - north) / (south - north));
        }
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
      geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
      geometry.setIndex(indices);
      geometry.computeVertexNormals();
      geometry.computeBoundingSphere();
      geometries.push(geometry);
      faces += indices.length / 3;
      group.add(new THREE.Mesh(geometry, material));
    }
  }
  return { material, geometries, faces };
}

async function fetchPayload(url, signal, fetchImpl) {
  const response = await fetchImpl(url, { signal });
  if (!response.ok) throw new Error(`Laden fehlgeschlagen: ${response.status}`);
  const payload = await response.arrayBuffer();
  const signature = new Uint8Array(payload, 0, Math.min(2, payload.byteLength));
  if (signature[0] !== 0x1f || signature[1] !== 0x8b) return { payload, bytes: payload.byteLength };
  const stream = new Blob([payload]).stream().pipeThrough(new DecompressionStream('gzip'));
  return { payload: await new Response(stream).arrayBuffer(), bytes: payload.byteLength };
}

function buildSpatialIndex(data) {
  const grid = new Map();
  const box = {};
  for (let i = 0; i < data.count; i++) {
    readBox(data.records, i, box);
    const extent = Math.hypot(box.width, box.depth) / 2;
    for (let x = Math.floor((box.x - extent) / CELL_SIZE); x <= Math.floor((box.x + extent) / CELL_SIZE); x++) {
      for (let z = Math.floor((box.z - extent) / CELL_SIZE); z <= Math.floor((box.z + extent) / CELL_SIZE); z++) {
        const key = tileKey(x, z);
        let indices = grid.get(key);
        if (!indices) grid.set(key, indices = []);
        indices.push(i);
      }
    }
  }
  return grid;
}

/** Load the immutable terrain once and stream official-LoD2-derived building volumes. */
export async function createCityStreamer({
  THREE, scene, manifestURL, excludeTiles = [], excludeTerrain = null,
  nearRadius = 1600, farRadius = 9000, budgets = {}, fetchImpl = globalThis.fetch,
}) {
  const controller = new AbortController();
  const { signal } = controller;
  const budget = { ...DEFAULT_BUDGET, ...budgets };
  const manifestPath = new URL(manifestURL, globalThis.location?.href);
  const loadStart = performance.now();
  const manifestData = await fetchPayload(manifestPath, signal, fetchImpl);
  const manifest = JSON.parse(new TextDecoder().decode(manifestData.payload));
  if (manifest.format !== 'berlin-browser-city-1' || manifest.tileSize !== 1000
      || manifest.origin[0] !== 391500 || manifest.origin[1] !== 5820500) {
    throw new Error('Unbekannter Berliner Kachelkatalog');
  }
  const [heightData, texture] = await Promise.all([
    fetchPayload(new URL(manifest.terrain.file, manifestPath), signal, fetchImpl),
    new THREE.TextureLoader().loadAsync(new URL(manifest.terrain.texture, manifestPath).href),
  ]);
  texture.colorSpace = THREE.SRGBColorSpace;
  const terrain = manifest.terrain;
  const heights = new Float32Array(heightData.payload);
  const groundHeight = makeGroundSampler(terrain, heights);
  const root = new THREE.Group();
  root.name = 'Berlin · Stadt';
  scene.add(root);
  const terrainMeshes = mountTerrain(THREE, root, terrain, heights, texture, excludeTerrain);
  const buildingsRoot = new THREE.Group();
  buildingsRoot.name = 'Berlin · Gebäudekacheln';
  root.add(buildingsRoot);
  const buildingGeometry = new THREE.BoxGeometry(1, 1, 1);
  const vertexColors = [];
  const normal = buildingGeometry.getAttribute('normal');
  const facadeColor = new THREE.Color(0xc9baa8);
  const roofColor = new THREE.Color(0x9b6b57);
  for (let i = 0; i < normal.count; i++) {
    const color = normal.getY(i) > 0.5 ? roofColor : facadeColor;
    vertexColors.push(color.r, color.g, color.b);
  }
  buildingGeometry.setAttribute('color', new THREE.Float32BufferAttribute(vertexColors, 3));
  const buildingMaterial = new THREE.MeshLambertMaterial({ vertexColors: true });
  const matrix = new THREE.Object3D();
  const cameraPosition = new THREE.Vector3();
  const projection = new THREE.Matrix4();
  const frustum = new THREE.Frustum();
  const scratchBox = new THREE.Box3();
  const excluded = new Set(excludeTiles);
  const tiles = manifest.tiles.filter(tile => !excluded.has(tile.id));
  const gridTiles = new Map(tiles.map(tile => [tileKey(tile.x, tile.z), tile]));
  const resident = new Map();
  const cache = new Map();
  const requested = new Set();
  const failed = new Map();
  let cachedBytes = 0;
  let residentInstances = 0;
  let updateAt = -Infinity;
  let disposed = false;
  const counters = {
    downloadBytes: manifestData.bytes + heightData.bytes + terrain.textureBytes,
    terrainReadyMs: Math.round(performance.now() - loadStart), lastLoadMs: 0,
    requests: 0, failedRequests: 0, lastError: '', queued: 0, nearTiles: 0, farTiles: 0, visibleTiles: 0,
  };

  function cacheKey(tile, level) {
    return `${tile.shard}:${level}`;
  }

  function available(tile, level) {
    const entry = cache.get(cacheKey(tile, level));
    if (!entry) return undefined;
    entry.used = performance.now();
    return entry.tiles.get(tileKey(tile.x, tile.z));
  }

  function queue(tile, level) {
    const key = cacheKey(tile, level);
    if (requested.size >= budget.requests || requested.has(key) || cache.has(key)
        || (failed.get(key) ?? 0) > performance.now()) return;
    const start = performance.now();
    requested.add(key);
    counters.requests++;
    const entry = manifest.shards[tile.shard][level];
    fetchPayload(new URL(entry.file, manifestPath), signal, fetchImpl)
      .then(({ payload, bytes }) => {
        if (disposed) return;
        cache.set(key, { tiles: decodeBuildingShard(payload), size: payload.byteLength, used: performance.now() });
        cachedBytes += payload.byteLength;
        counters.downloadBytes += bytes;
        counters.lastLoadMs = Math.round(performance.now() - start);
        failed.delete(key);
      })
      .catch(error => {
        if (disposed) return;
        counters.failedRequests++;
        counters.lastError = error.message;
        failed.set(key, performance.now() + RETRY_DELAY_MS);
      })
      .finally(() => requested.delete(key));
  }

  function remove(tileId) {
    const tile = resident.get(tileId);
    if (!tile) return;
    resident.delete(tileId);
    residentInstances -= tile.mesh.count;
    tile.mesh.removeFromParent();
    tile.mesh.dispose();
  }

  function mount(tile, level, data) {
    const before = resident.get(tile.id);
    if (residentInstances + data.count - (before?.mesh.count ?? 0) > budget.instances) return;
    remove(tile.id);
    const mesh = new THREE.InstancedMesh(buildingGeometry, buildingMaterial, data.count);
    mesh.name = tile.id;
    mesh.position.set(tile.x, 0, tile.z);
    const box = {};
    for (let i = 0; i < data.count; i++) {
      readBox(data.records, i, box);
      // The coarser terrain can cross a real foundation on steep ground. Move
      // the proxy with the rendered ground while preserving its surveyed height.
      const base = groundHeight(tile.x + box.x, tile.z + box.z) - 0.2;
      matrix.position.set(box.x, base + box.height / 2, box.z);
      matrix.rotation.set(0, -box.yaw, 0);
      matrix.scale.set(box.width, box.height, box.depth);
      matrix.updateMatrix();
      mesh.setMatrixAt(i, matrix.matrix);
    }
    mesh.instanceMatrix.needsUpdate = true;
    mesh.computeBoundingSphere();
    buildingsRoot.add(mesh);
    resident.set(tile.id, { mesh, level });
    residentInstances += data.count;
  }

  function update(camera) {
    const now = performance.now();
    if (disposed || now - updateAt < UPDATE_INTERVAL_MS) return;
    updateAt = now;
    camera.updateWorldMatrix(true, false);
    camera.getWorldPosition(cameraPosition);
    frustum.setFromProjectionMatrix(projection.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
    const { x, y, z } = cameraPosition;
    const altitude = y - groundHeight(x, z);
    const visible = tile => {
      scratchBox.min.set(tile.x - 620, terrain.elevationRange[0] - 25, tile.z - 620);
      scratchBox.max.set(tile.x + 620, terrain.elevationRange[1] + 450, tile.z + 620);
      return frustum.intersectsBox(scratchBox);
    };
    const plan = planBuildingTiles(tiles, x, z, {
      nearRadius, airborne: altitude > 500, farRadius: Math.min(28_000, farRadius + Math.max(0, altitude - 500)),
      tileLimit: budget.tiles, visible,
    });
    const wanted = new Set(plan.map(({ tile }) => tile.id));
    for (const tileId of resident.keys()) if (!wanted.has(tileId)) remove(tileId);
    const protectedCache = new Set();
    counters.queued = 0;
    let remainingInstances = budget.instances;
    for (const { tile, level } of plan) {
      if (tile[level] > remainingInstances) {
        remove(tile.id);
        continue;
      }
      remainingInstances -= tile[level];
      const key = cacheKey(tile, level);
      protectedCache.add(key);
      const data = available(tile, level);
      if (!data) {
        queue(tile, level);
        counters.queued++;
      } else if (resident.get(tile.id)?.level !== level) {
        mount(tile, level, data);
      }
    }
    if (cachedBytes > budget.cacheBytes) {
      // Keep leased cache entries through the current update, then evict the
      // least recently used entry, including already rendered shards if needed.
      const ordered = [...cache].sort((a, b) => Number(protectedCache.has(a[0])) - Number(protectedCache.has(b[0]))
        || a[1].used - b[1].used);
      for (const [key, entry] of ordered) {
        if (cachedBytes <= budget.cacheBytes) break;
        cache.delete(key);
        cachedBytes -= entry.size;
      }
    }
    counters.nearTiles = [...resident.values()].filter(tile => tile.level === 'near').length;
    counters.farTiles = resident.size - counters.nearTiles;
    counters.visibleTiles = plan.filter(({ tile }) => resident.has(tile.id) && visible(tile)).length;
  }

  function around(x, z, radius) {
    const neighbors = [];
    const step = manifest.tileSize;
    for (let tx = Math.floor((x - radius + 500) / step) * step; tx <= x + radius + 500; tx += step) {
      for (let tz = Math.floor((z - radius + 500) / step) * step; tz <= z + radius + 500; tz += step) {
        const tile = gridTiles.get(tileKey(tx, tz));
        if (tile) neighbors.push(tile);
      }
    }
    return neighbors;
  }

  function readyAt(x, z) {
    return around(x, z, 35).every(tile => Boolean(available(tile, 'near')));
  }

  function prefetch(x, z) {
    if (!disposed) for (const tile of around(x, z, 200)) queue(tile, 'near');
  }

  function collides(x, z, radius) {
    const [west, north, east, south] = terrain.bounds;
    if (x - radius < west || x + radius > east || z - radius < north || z + radius > south) return true;
    const box = {};
    for (const tile of around(x, z, radius + 120)) {
      const data = available(tile, 'near');
      if (!data) continue;
      data.grid ??= buildSpatialIndex(data);
      const px = x - tile.x;
      const pz = z - tile.z;
      for (let i = Math.floor((px - radius) / CELL_SIZE); i <= Math.floor((px + radius) / CELL_SIZE); i++) {
        for (let j = Math.floor((pz - radius) / CELL_SIZE); j <= Math.floor((pz + radius) / CELL_SIZE); j++) {
          for (const record of data.grid.get(tileKey(i, j)) ?? []) {
            if (intersectsBuilding(px, pz, radius, readBox(data.records, record, box))) return true;
          }
        }
      }
    }
    return false;
  }

  function metrics() {
    return { ...counters, inFlight: requested.size, residentTiles: resident.size,
      residentInstances, cachedBytes, instanceBufferBytes: residentInstances * 64,
      terrainTriangles: terrainMeshes.faces, buildingTriangles: residentInstances * 12 };
  }

  function dispose() {
    disposed = true;
    controller.abort();
    for (const key of resident.keys()) remove(key);
    root.removeFromParent();
    for (const geometry of terrainMeshes.geometries) geometry.dispose();
    terrainMeshes.material.dispose();
    buildingGeometry.dispose();
    buildingMaterial.dispose();
    texture.dispose();
    cache.clear();
    cachedBytes = 0;
  }

  return { update, dispose, groundHeight, collides, readyAt, prefetch, metrics, manifest, root };
}
