# Berlin navigation RPT review

The verifier checks one generated Berlin route mission against its signed route plan, final DayZServer RPT and independently observed runtime package and mesh. It does not start the game. A geometry-capture RPT is a separate recording and cannot serve as route-test evidence.

Run the bounded mission with the verified navigation-bearing addon and a fresh profile. If the geometry capture included Riffy Survivors, the launcher pins that same companion archive. The verifier checks the RPT's engine version, addon command and PBO loads. It also checks the probe's batch and terrain markers, the route order, the expected polygons, waypoint counts and reported endpoint positions. The pinned Enforce mission checks the actual doorway crossing and final waypoint before writing a successful path. A repeated floor point is reported separately from a traversed path.

Provide a launch receipt for that specific run. The trusted launcher or operator supplies the SHA-256 values of the verified inputs and the completed RPT. The launch receipt identifies what was observed and is not constructed from the probe's printed terrain marker. That marker identifies the source package before the navmesh was added.

| Receipt fields | Source |
|---|---|
| `format`, `evidenceKind` | `riffy-berlin-signed-nav-route-launch-1` and `engine_rpt` for observed engine evidence |
| `routePlanSha256`, `batch`, `missionTemplate`, `missionInitSha256` | Exact signed route plan and the mission actually launched |
| `world`, `worldSizeM` | `berlinfull` and `49152` |
| `baseTerrainPboSha256`, `loadedTerrainPboSha256` | Original terrain in the plan and the runtime terrain archive containing the mesh |
| `loadedWrpSha256`, `loadedModelArchivesSha256` | Embedded OPRW and every observed non-terrain archive, keyed by PBO filename |
| `loadedNavmeshSha256`, `navmeshInfoSha256` | The mesh member in the runtime package and the exact `dayzmake navmesh info --json --tiles` result from those bytes |
| `dayzServerSha256`, `dayzVersion` | The executable launched and the version in the RPT banner |
| `addonRoot`, `rptSha256` | Isolated addon directory as printed in the RPT PBO paths, and the final RPT SHA-256 |
| `survivorsArchiveSha256` | Present only when the isolated runtime used the signed Riffy Survivors companion |

Use the prepared mesh verification and package checks before creating the launch receipt. This offline reader corroborates those bindings and checks the mesh’s inspected coverage. It does not read the full terrain package or identify a loaded mesh from path output alone.

```bash
python3 verify_signed_path_rpt.py \
  --plan "$ROUTE_PLAN" --batch navroute11 --mission "$MISSION_INIT" \
  --launch-receipt "$LAUNCH_RECEIPT" --rpt "$RUNTIME_RPT" \
  --mesh-info "$MESH_INFO" --output "$RESULT"
```

Exit 0 means the supplied batch is complete and every expected path passed or was explicitly a same-floor probe. Exit 1 means complete evidence recorded at least one route failure. Exit 2 rejects incomplete, contradictory or wrongly bound evidence. Batch results cover only the requested mission group. They do not approve the map or validate player movement, door interactions or AI spawns.

Use the prepared `navrouteall` batch to run the original route groups in a single engine start. Its plan binds the combined script and preserves each original capture rectangle. The verifier checks every probe in the recorded group order.

When DayZ leaves the last block of its RPT buffered, use the raw console log from the same sealed process. The receipt uses `engine_rpt_and_console` and includes `engineConsoleSha256`. Pass the log with `--engine-console`. The verifier authenticates the startup from the RPT, requires its probe records and any partial final record to agree with the console, and verifies the complete console sequence. Keep both original files.

For offline tests, set `evidenceKind` to `synthetic_fixture` and pass `--synthetic-fixture`. This mode checks parsing and evidence rules while leaving engine acceptance false, including when every fixture route is marked as passing. Run `python3 -B test_verify_signed_path_rpt.py -v` to exercise the negative cases.
