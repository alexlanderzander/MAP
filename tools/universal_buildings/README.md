# Universal Berlin buildings

Parametric Berlin building archetypes generated in Blender and exported as **glTF 2.0**, usable in any engine.
One generator per archetype; parameters (frontage, depth, floors, roof) are filled from official footprints
(ALKIS), measured heights (LoD2) and building age/type (Berlin open data). Engine adapters translate the
naming conventions below; the generator itself knows no engine.

## Conventions inside each .glb

| Node name | Meaning | Engine mapping |
|---|---|---|
| `LOD0`, `LOD1`, `LOD2` | visual meshes, near → far | DayZ resolution LODs, Unreal/Unity LOD group |
| `COL_<n>` | one convex collision piece each | DayZ Geometry/View/Fire components, Unreal `UCX_`, Godot convex shape |
| `NAV_<n>` | walkable surfaces (floors, stairs, landings) | DayZ Roadway LOD, navmesh input elsewhere |
| `DOOR_<n>` | door leaf; extras: `hinge` (local axis point), `open_deg` | DayZ: left out for now (open doorways), later animation + memory points; Unreal/Godot hinge |
| `LOOT_<n>` | empty; extras: `category` (`residential`, `kitchen`, `office` …) | DayZ CE proxy, spawn points elsewhere |
| `ENTRANCE_<n>` | empty at an outside door, facing outwards | spawn/AI hints |

Units are metres. Axes follow glTF (+Y up). The model origin is the footprint centre at ground level
(top of the pavement in front of the main entrance), so `y = 0` sits on the terrain.

Every model has a sidecar `<name>.json` with archetype, parameters, dimensions, floor count, door/loot counts,
texture sources and licences.

## Archetypes

| Archetype | Status |
|---|---|
| `altbau_mittelhaus` — Gründerzeit mid-block house, 4–6 storeys, mansard roof, stairwell, 2 flats per floor | prototype |
| `altbau_eckhaus`, `plattenbau_wbs70`, `zeilenbau_50er`, `stadtvilla`, `gewerbehof` | planned |

## Licences

Generated geometry: project-owned. Textures: Poly Haven (CC0). Footprints/heights: Geoportal Berlin
(dl-de/zero-2-0), ALKIS. No Bohemia Interactive assets are used, so the output may be used in any game.

## DayZ adapter

`blender -b --factory-startup --python dayz_adapter.py -- BUILDING.glb A3OB_DIR OUT_DIR GAME_FOLDER` writes the MLOD
(visual 0/2/8, Geometry per `COL_n` with View/Fire copies, Roadway from `NAV_n`), a CE `mapgroupproto` group from
`LOOT_n` and a `CfgVehicles` class. Binarize natively on Windows with `../photogrammetry/bin-models.ps1`.
