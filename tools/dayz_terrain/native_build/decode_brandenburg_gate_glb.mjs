import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [source, decoder, target] = process.argv.slice(2);
assert.equal(process.argv.length, 5, 'Usage: node decode_brandenburg_gate_glb.mjs ORIGINAL_GLB MESHOPT_JS NEW_GLB');
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const input = readFileSync(source);
assert.equal(sha256(input), '1483b99707550da8a076eaecaa9c105dff4f8816f1b70f5c93e93043c69cc095');
assert.equal(sha256(readFileSync(decoder)), 'cb08bf53ad8ad9693d8bb759b2dbade350eb38bcce63d005385e225b564c5f6a');
const { MeshoptDecoder } = await import(pathToFileURL(resolve(decoder)).href);
await MeshoptDecoder.ready;
assert.equal(input.toString('ascii', 0, 4), 'glTF');
assert.equal(input.readUInt32LE(4), 2);
assert.equal(input.readUInt32LE(8), input.length);
const jsonBytes = input.readUInt32LE(12);
const doc = JSON.parse(input.toString('utf8', 20, 20 + jsonBytes));
assert.equal(input.toString('ascii', 24 + jsonBytes, 28 + jsonBytes), 'BIN\0');
const previous = input.subarray(28 + jsonBytes);
const buffers = [];
let size = 0;
function addBuffer(data) {
    const offset = size;
    const padded = Math.ceil(data.length / 4) * 4;
    buffers.push(data, Buffer.alloc(padded - data.length));
    size += padded;
    return offset;
}
const views = doc.bufferViews.map(view => {
    const ext = view.extensions?.EXT_meshopt_compression;
    let data;
    if (ext) {
        assert.equal(ext.buffer, 0);
        const first = ext.byteOffset ?? 0;
        assert(first + ext.byteLength <= previous.length);
        data = Buffer.alloc(ext.count * ext.byteStride);
        assert.equal(data.length, view.byteLength);
        MeshoptDecoder.decodeGltfBuffer(data, ext.count, ext.byteStride, previous.subarray(first, first + ext.byteLength), ext.mode, ext.filter);
        delete view.extensions.EXT_meshopt_compression;
        if (Object.keys(view.extensions).length === 0) delete view.extensions;
    } else {
        assert.equal(view.buffer, 0);
        const first = view.byteOffset ?? 0;
        assert(first + view.byteLength <= previous.length);
        data = previous.subarray(first, first + view.byteLength);
    }
    view.buffer = 0;
    view.byteOffset = addBuffer(data);
    return data;
});
const types = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };
const storage = {
    5120: [1, 'readInt8', 127, -1],
    5121: [1, 'readUInt8', 255, 0],
    5122: [2, 'readInt16LE', 32767, -1],
    5123: [2, 'readUInt16LE', 65535, 0],
};
const convert = new Set(doc.meshes.flatMap(mesh => mesh.primitives.flatMap(primitive =>
    Object.entries(primitive.attributes).filter(([name]) => !name.startsWith('JOINTS_')).map(([, identity]) => identity))));
for (const identity of convert) {
    const accessor = doc.accessors[identity];
    if (accessor.componentType === 5126) continue;
    assert(!accessor.sparse);
    assert(types[accessor.type] && storage[accessor.componentType]);
    const dimensions = types[accessor.type];
    const [byteWidth, method, max, min] = storage[accessor.componentType];
    const from = views[accessor.bufferView];
    const stride = doc.bufferViews[accessor.bufferView].byteStride ?? byteWidth * dimensions;
    const data = Buffer.alloc(accessor.count * dimensions * 4);
    const lows = Array(dimensions).fill(Infinity);
    const highs = Array(dimensions).fill(-Infinity);
    for (let item = 0; item < accessor.count; item++) {
        for (let axis = 0; axis < dimensions; axis++) {
            const raw = from[method]((accessor.byteOffset ?? 0) + item * stride + axis * byteWidth);
            const value = Math.fround(accessor.normalized ? Math.max(min, raw / max) : raw);
            data.writeFloatLE(value, (item * dimensions + axis) * 4);
            lows[axis] = Math.min(lows[axis], value);
            highs[axis] = Math.max(highs[axis], value);
        }
    }
    doc.bufferViews.push({ buffer: 0, byteOffset: addBuffer(data), byteLength: data.length, target: 34962 });
    accessor.bufferView = doc.bufferViews.length - 1;
    accessor.byteOffset = 0;
    accessor.componentType = 5126;
    if (accessor.min) accessor.min = lows;
    if (accessor.max) accessor.max = highs;
    delete accessor.normalized;
}
for (const field of ['extensionsUsed','extensionsRequired']) {
    doc[field] = (doc[field] ?? []).filter(e => !['KHR_mesh_quantization','EXT_meshopt_compression'].includes(e));
    if (doc[field].length === 0) delete doc[field];
}
doc.buffers = [{ byteLength: size }];
const json = Buffer.from(JSON.stringify(doc));
const padding = Buffer.alloc((4-json.length%4)%4, 0x20);
const header = Buffer.alloc(20);
header.write('glTF', 0, 'ascii');
header.writeUInt32LE(2, 4);
header.writeUInt32LE(28 + json.length + padding.length + size, 8);
header.writeUInt32LE(json.length + padding.length, 12);
header.write('JSON', 16, 'ascii');
const binHeader = Buffer.alloc(8);
binHeader.writeUInt32LE(size, 0);
binHeader.write('BIN\0', 4, 'ascii');
const output = Buffer.concat([header, json, padding, binHeader, ...buffers]);
assert.equal(sha256(output), '525efcb388792f85bc2dde13c1d8e1ec55e92823baed65819d4a6a642cdfa6fa');
writeFileSync(target, output, { flag: 'wx' });
