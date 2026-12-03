#!/usr/bin/env python3
"""Survey native CE encounter sites and build a review-only XML preview for BerlinFull."""

import argparse
from collections import defaultdict
from hashlib import sha256
import gzip
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from shapely import STRtree, make_valid
from shapely.geometry import Point, shape

from verify_city_wrp import digest, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'dayz_assets'))
from native_ground import NativeGround

ORIGIN = (368000, 5796000)
SIZE = 49152
FRAME = (*ORIGIN, ORIGIN[0] + SIZE, ORIGIN[1] + SIZE)
URBAN_RADIUS = 24
HERD_RADIUS = 18
BUILDING_SEARCH_RADIUS = 90
MINIMUM_SITE_SEPARATION = 750
URBAN_TYPES = {'1', '2', '3', '4', '5', '6', '8', '14'}
INDUSTRIAL_TYPES = {'15', '16'}
VILLAGE_TYPES = {'10', '11', '12', '13'}


def load_geojson(path, inputs):
    raw = path.read_bytes()
    inputs[str(path)] = sha256(raw).hexdigest()
    feature_collection = json.loads(raw)
    require(feature_collection["crs"]["properties"]["name"].endswith("25833"), f"Wrong coordinate system: {path}")
    return feature_collection["features"]


def rounded_point(point):
    return Point(round(point.x, 1), round(point.y, 1))


def world_xy(point):
    return round(point.x - ORIGIN[0], 1), round(point.y - ORIGIN[1], 1)


def district_shapes(rows):
    return {f"{int(row['properties'].get('id', row['properties'].get('gem'))):02d}":
            make_valid(shape(row["geometry"])) for row in rows}


def terrain_grades(ground, p, radius):
    step = ground.step
    x, z = world_xy(p)
    grades = []
    # Check both native triangles of every cell that intersects the circle. An extra
    # triangle on the perimeter can reject a site but cannot hide a steep triangle.
    for iz in range(math.floor((z - radius) / step), math.floor((z + radius) / step) + 1):
        dz = max(0, iz * step - z, z - (iz + 1) * step)
        for ix in range(math.floor((x - radius) / step), math.floor((x + radius) / step) + 1):
            dx = max(0, ix * step - x, x - (ix + 1) * step)
            if dx * dx + dz * dz > radius * radius:
                continue
            a, b = ground._vertex(ix, iz), ground._vertex(ix + 1, iz)
            c, d = ground._vertex(ix, iz + 1), ground._vertex(ix + 1, iz + 1)
            if not all(map(math.isfinite, (a, b, c, d))):
                return math.inf
            grades.extend((math.hypot(b-a, c-a) / step, math.hypot(d-c, d-b) / step))
    return max(grades)


def screen(point, radius, borough, water, ground, max_grade):
    x, z = world_xy(point)
    if not (radius + 12 <= x <= SIZE - radius - 24 and radius + 12 <= z <= SIZE - radius - 24):
        return None
    if not borough.covers(point) or borough.boundary.distance(point) < radius + 0.1:
        return None
    if len(water.query(point, predicate="dwithin", distance=radius + 4)):
        return None
    grade = terrain_grades(ground, point, radius)
    if grade > max_grade:
        return None
    return {"x": x, "z": z, "radius": radius, "terrainY": round(ground.height(point.x, point.y), 4),
            "maxTriangleGradePct": round(100 * grade, 3)}


def infected_candidates(roads, buildings, borough_codes, inputs):
    by_borough = defaultdict(list)
    for path in roads:
        for row in load_geojson(path, inputs):
            properties = row["properties"]
            district = borough_codes.get(properties.get("bezirk"))
            if not district or properties.get("verkehrsebene") != 0 or properties.get("strassenklasse2") != "STRA":
                continue
            centerline = shape(row["geometry"])
            if centerline.is_empty or centerline.length < 20:
                continue
            point = rounded_point(centerline.interpolate(0.5, normalized=True))
            nearby = len(buildings.query(point, predicate="dwithin", distance=BUILDING_SEARCH_RADIUS))
            if nearby >= 4:
                by_borough[district].append((nearby, row["id"], point, properties.get("strassenname")))
    return by_borough


def infected_sites(candidates, district, boundary, water, ground, geography, limit):
    found = []
    selected = []
    for nearby, road_id, point, road in sorted(candidates, key=lambda row: (-row[0], row[1])):
        if any(point.distance(other) < MINIMUM_SITE_SEPARATION for other in selected):
            continue
        site = screen(point, URBAN_RADIUS, boundary, water, ground, 0.18)
        if site is None:
            continue
        located, locality = geography.locate(site["x"], site["z"])
        if located != district or locality is None:
            continue
        site.update(min=1, max=3, locality=locality, street=road, sourceCenterline=road_id, nearbyLootGroups=nearby)
        found.append(site)
        selected.append(point)
        if len(found) == limit:
            break
    return found


def classify_infected(districts, structure_pages, inputs):
    indexed = [(row['id'], zone) for row in districts for zone in row['infected']]
    points = [Point(ORIGIN[0] + zone['x'], ORIGIN[1] + zone['z']) for _, zone in indexed]
    targets = STRtree(points)
    nearest = {}
    types = dict.fromkeys(URBAN_TYPES, 'InfectedCity') | dict.fromkeys(INDUSTRIAL_TYPES, 'InfectedIndustrial')
    types.update(dict.fromkeys(VILLAGE_TYPES, 'InfectedVillage'))
    for path in structure_pages:
        for row in load_geojson(path, inputs):
            properties = row['properties']
            category = properties.get('ststrnr')
            if category not in types:
                continue
            geometry = shape(row['geometry'])
            for index in targets.query(geometry, predicate='dwithin', distance=55):
                if indexed[index][0] != properties['bez']:
                    continue
                candidate = (geometry.distance(points[index]), row['id'], category)
                if index not in nearest or candidate < nearest[index]:
                    nearest[index] = candidate
    require(len(nearest) == len(indexed), 'Official structure is missing for one or more road sites')
    for index, (_, zone) in enumerate(indexed):
        distance, source, category = nearest[index]
        zone.update(event=types[category], nearestOfficialBlock=source, officialStructureType=category,
                    nearestOfficialBlockDistanceM=round(distance, 2))


def read_woodland(path, inputs):
    inputs[str(path)] = digest(path)
    with gzip.open(path, 'rt') as stream:
        for line in stream:
            row = json.loads(line)
            polygon = make_valid(shape(row["geometry"]))
            if polygon.area >= 4500:
                yield row["properties"]["osmId"], polygon


def habitat_sites(woodland, boundary, water, ground, limit):
    found = []
    selected = []
    for identifier, forest in woodland:
        if not boundary.intersects(forest):
            continue
        habitat = boundary.intersection(forest)
        inner = habitat.buffer(-HERD_RADIUS - 1)
        if inner.is_empty:
            continue
        origin = inner.representative_point()
        if any(other.distance(origin) < MINIMUM_SITE_SEPARATION for other in selected):
            continue
        zones = []
        for dx, dz in ((0, 0), (40, 0), (0, 40), (-40, 0), (0, -40)):
            point = rounded_point(Point(origin.x + dx, origin.y + dz))
            if not inner.covers(point):
                continue
            zone = screen(point, HERD_RADIUS, boundary, water, ground, 0.30)
            if zone is None:
                continue
            zone['kind'] = 'Rest' if zones else 'Graze'
            zones.append(zone)
            if len(zones) == 2:
                break
        if len(zones) == 2:
            selected.append(origin)
            found.append({"event": "AnimalWildBoar" if found else "AnimalRoeDeer", "osmWoodlandId": identifier,
                          "zones": zones})
            if len(found) == limit:
                break
    return found


def base_inputs(args):
    package_path = args.package / 'package-proof.json'
    stage_path = args.stage / 'stage-proof.json'
    mission_path = args.mission / 'proof.json'
    package, stage, mission = (json.loads(path.read_bytes()) for path in (package_path, stage_path, mission_path))
    require(package['compilerStageProofSha256'] == digest(stage_path)
            and mission['terrainPackageProofSha256'] == digest(package_path)
            and mission['nativeWrpSha256'] == package['wrp_sha256']
            and mission['terrainArchiveSha256'] == package['archives_sha256']['berlinfull.pbo'],
            'The compiler, terrain package and loot/vehicle mission must describe the same world')
    base = args.mission / 'mission-overlay'
    for name in ('init.c', 'mapgrouppos.xml', 'mapgroupproto.xml', 'cfgeventspawns.xml', 'db/events.xml'):
        require(digest(base / name) == mission['verifiedOverlayFilesSha256'][name], f'Changed mission member {name}')
    bindings = {'compilerStageProofSha256': digest(stage_path), 'packageProofSha256': digest(package_path),
                'sourceMissionProofSha256': digest(mission_path), 'editableWrpSha256FromStage': stage['editableWrpSha256'],
                'compiledWrpSha256': mission['nativeWrpSha256'], 'terrainArchiveSha256': mission['terrainArchiveSha256']}
    return base, bindings


def stage_preview(base, authored, infected, wildlife, reports, output):
    # Preserve stock Loot, the fixed test vehicle and every other parent event and position.
    spawns = ET.parse(base / 'cfgeventspawns.xml').getroot()
    names = {node.attrib['name'] for node in spawns.findall('event')}
    require(not names.intersection(wildlife), 'A selected wildlife event already has a parent spawn definition')
    spawns.extend(authored['cfgeventspawns.xml'])
    events = ET.parse(base / 'db/events.xml').getroot()
    found = set()
    for event in events.findall('event'):
        name = event.attrib['name']
        if name in infected or name in wildlife:
            event.find('active').text = '1'
            found.add(name)
    require(found == infected | wildlife, 'The signed mission is missing a stock encounter event definition')
    preview = authored | {'cfgeventspawns.xml': spawns, 'db/events.xml': events}
    hashes = {}
    for name, root in preview.items():
        path = output / 'ce-preview' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        ET.indent(root)
        ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)
        hashes[name] = digest(path)
    reports.update(previewXmlSha256=hashes, activeEventNames=sorted(event.attrib['name'] for event in events
                   if event.findtext('active') == '1'), parentKeptFilesSha256={name: digest(base / name) for name in
                   ('init.c', 'mapgrouppos.xml', 'mapgroupproto.xml')})


def run(args):
    require(not args.output.exists(), f'Output already exists: {args.output}')
    sys.path.insert(0, str(args.riffy / 'outputs/berlin/survival'))
    from encounters import footprint_tiles, zone_documents
    from geography import BerlinGeography
    sys.path.insert(0, str(args.riffy / 'outputs/berlin/native_deploy'))
    from nav_capture_proof import TILE_METRES
    base, bindings = base_inputs(args)
    wrp = args.stage / 'project/riffy/berlinfull/berlinfull.wrp'
    require(digest(wrp) == bindings['editableWrpSha256FromStage'], 'Editable terrain differs from its stage receipt')
    geography = BerlinGeography(args.districts, args.localities)
    borough_codes = {name: code for code, name in geography.names.items()}
    inputs = {str(args.localities): digest(args.localities)}
    boundaries = district_shapes(load_geojson(args.districts, inputs))
    water = STRtree([make_valid(shape(row['geometry'])) for row in load_geojson(args.water, inputs)])
    loot = []
    for group in ET.parse(base / 'mapgrouppos.xml').findall('group'):
        x, _, z = map(float, group.attrib['pos'].split())
        loot.append(Point(ORIGIN[0] + x, ORIGIN[1] + z))
    candidates = infected_candidates(sorted(args.roads.glob('page-*.json')), STRtree(loot), borough_codes, inputs)
    require(candidates, 'No road sections match the carried native loot placements; check the input directory')
    woodland = sorted(read_woodland(args.woodland, inputs), key=lambda row: (-row[1].area, row[0]))
    require(woodland, 'No eligible woodland polygons in the supplied GeoJSONL')
    with NativeGround(wrp, FRAME) as ground:
        districts = [{'id': code, 'infected': infected_sites(candidates[code], code, boundary, water, ground,
                                                            geography, args.per_district),
                      'wildlife': habitat_sites(woodland, boundary, water, ground, args.per_district)}
                     for code, boundary in sorted(boundaries.items())]
    classify_infected(districts, sorted(args.urban_structure.glob('page-*.json')), inputs)
    authored, infected, wildlife, stats = zone_documents(args.vanilla, districts, geography, SIZE)
    required_tiles = set()
    for district in districts:
        circles = district['infected'] + [zone for herd in district['wildlife'] for zone in herd['zones']]
        local_tiles = {tile for zone in circles for tile in footprint_tiles(zone, TILE_METRES)}
        district['requiredNativeTiles'] = sorted(local_tiles)
        required_tiles.update(local_tiles)
    reports = {'format': 'berlinfull-encounter-review-v1', **bindings, 'sourceFilesSha256': inputs,
               'placedLootGroups': len(loot), 'eligibleRoadSections': sum(map(len, candidates.values())),
               'eligibleWoodlandPolygons': len(woodland), 'districts': districts, 'counts': stats,
               'requiredNativeTiles': sorted(required_tiles),
               'nativeNavmesh': None, 'engineRun': False, 'releaseApproval': False}
    with TemporaryDirectory(prefix='.berlin-encounters-', dir=args.output.parent) as temp:
        destination = Path(temp) / args.output.name
        destination.mkdir()
        stage_preview(base, authored, infected, wildlife, reports, destination)
        plan = destination / 'required-nav-tiles.tsv'
        with plan.open('x') as stream:
            stream.write('x\tz\n')
            for x, z in sorted(required_tiles):
                stream.write(f'{x}\t{z}\n')
        reports['requiredNativeTilePlanSha256'] = digest(plan)
        (destination / 'proof.json').write_text(json.dumps(reports, indent=2, allow_nan=False) + '\n')
        destination.rename(args.output)
    print(args.output / 'proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('riffy', 'vanilla', 'package', 'stage', 'mission', 'districts', 'localities', 'water', 'woodland',
                 'roads', 'urban-structure', 'output'):
        parser.add_argument(f'--{name}', type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument('--per-district', type=int, default=2)
    args = parser.parse_args()
    if args.per_district < 1:
        parser.error('--per-district must be positive')
    run(args)


if __name__ == '__main__':
    main()
