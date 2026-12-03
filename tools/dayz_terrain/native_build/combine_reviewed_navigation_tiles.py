#!/usr/bin/env python3
"""Combine door-route and CE territory capture tiles for one exact signed Berlin build."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_city_wrp import digest, require


def combine(encounters, routes, output):
    ce, route = (json.loads(path.read_bytes()) for path in (encounters, routes))
    fields = {'compiledWrpSha256': 'compiledWrpSha256', 'compilerStageProofSha256': 'compilerStageProofSha256',
              'packageProofSha256': 'packageProofSha256', 'terrainArchiveSha256': 'terrainPboSha256'}
    require(all(ce[name] == route[other] for name, other in fields.items()),
            'Encounter and door plans must refer to the same signed native world and compiler stage')
    grid = route['grid']
    require((grid['tileWidthM'], grid['tileLengthM']) == (50, 50), 'Expected the native Berlin 50 m capture grid')
    encounter_tiles = {tuple(tile) for tile in ce['requiredNativeTiles']}
    route_tiles = {tuple(tile) for area in route['captureGroups'] for tile in area['coordinates']}
    union = encounter_tiles | route_tiles
    require(encounter_tiles and route_tiles and len(route_tiles) == route['uniqueCaptureTiles']
            and len(encounter_tiles) == len(ce['requiredNativeTiles'])
            and all(type(x) is int and type(z) is int and 0 <= x < grid['columns'] and 0 <= z < grid['rows']
                    for x, z in union), 'Invalid or out-of-range tile inventory in the reviewed plans')
    require(not output.exists() and not output.is_symlink(), f'Output already exists: {output}')
    with TemporaryDirectory(prefix='.berlin-nav-review-', dir=output.parent) as temp:
        stage = Path(temp) / output.name
        stage.mkdir()
        tiles = stage / 'required-nav-tiles.tsv'
        with tiles.open('x') as stream:
            stream.write('x\tz\n')
            for x, z in sorted(union):
                stream.write(f'{x}\t{z}\n')
        result = {name: ce[name] for name in fields} | {
            'format': 'berlinfull-combined-native-capture-plan-v1',
            'encounterProofSha256': digest(encounters), 'doorRoutePlanSha256': digest(routes),
            'encounterTiles': len(encounter_tiles), 'doorRouteTiles': len(route_tiles),
            'sharedTiles': len(encounter_tiles & route_tiles), 'uniqueTiles': len(union),
            'requiredNativeTilePlanSha256': digest(tiles), 'nativeCaptureRun': False,
        }
        (stage / 'proof.json').write_text(json.dumps(result, indent=2) + '\n')
        stage.rename(output)
    print(output / 'proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--encounters', type=Path, required=True)
    parser.add_argument('--routes', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    combine(args.encounters, args.routes, args.output)


if __name__ == '__main__':
    main()
