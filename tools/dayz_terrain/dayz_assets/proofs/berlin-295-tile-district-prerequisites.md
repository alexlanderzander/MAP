# Berlin district prerequisites at 295 sealed geometry tiles

The active geometry writer has sealed **295 of 925** official catalog tiles. All 925 local ZIPs match the pinned inventory file names and sizes. The sealed source checkpoints additionally match their official archive SHA-256 values. The large source archives and individual geometry or model payloads were left in place. The readiness audit used the sealed geometry checkpoint data, editable MLOD ledgers, seven signed model indexes and the 21 available signed-tile placements needed to reconcile signed owners. The ALKIS index has 784,263 valid footprints in its audited extent.

The sealed geometry contains 178,625 model rows from 179,682 official LoD2 records, including 103,988 whole-floor candidates and 4,500 localized entry rooms. The editable MLOD ledgers cover 291 tiles with 176,493 models. The four outstanding editable exports are LoD2_380_5819 (308 source records and a separate verified signed recovery shard), LoD2_383_5824 (4 records), LoD2_384_5810 (1,107) and LoD2_384_5818 (713). The exporter reported a collision-selection limit in LoD2_383_5824 and degenerate visual faces in the other three raw cohort exports.

The current combined editable WRP references 22 signed city shards with 9,221 physical models for 9,218 official building owners. The three extra models are split building parts. In the 21 comparable sealed source tiles, all 8,679 signed owners match the official geometry IDs exactly. That leaves 169,946 geometry rows outside the comparable signed subset. The signed Potsdamer tile LoD2_389_5818 contributes 539 owners ahead of the active source prefix. The combined world has an initial native readback. Its final package, traversability, Central Economy and Windows gameplay have separate checks.

## All twelve districts

A tile is counted for every district it overlaps with positive area. Area is clipped to the actual district boundary. Building models were counted by exact source ID only in the signed tiles whose current geometry receipts were available.

| District | Official tiles | Geometry | Pending geometry | Editable MLOD | Signed shard tiles | Sealed geometry km² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mitte | 60 | 1 | 59 | 1 | 1 | 0.026 |
| Friedrichshain-Kreuzberg | 38 | 0 | 38 | 0 | 1 | 0.000 |
| Pankow | 126 | 0 | 126 | 0 | 0 | 0.000 |
| Charlottenburg-Wilmersdorf | 85 | 62 | 23 | 60 | 2 | 46.255 |
| Spandau | 122 | 122 | 0 | 122 | 6 | 89.544 |
| Steglitz-Zehlendorf | 124 | 93 | 31 | 92 | 15 | 74.509 |
| Tempelhof-Schöneberg | 77 | 0 | 77 | 0 | 0 | 0.000 |
| Neukölln | 69 | 0 | 69 | 0 | 0 | 0.000 |
| Treptow-Köpenick | 176 | 0 | 176 | 0 | 0 | 0.000 |
| Marzahn-Hellersdorf | 83 | 0 | 83 | 0 | 0 | 0.000 |
| Lichtenberg | 77 | 0 | 77 | 0 | 0 | 0.000 |
| Reinickendorf | 114 | 64 | 50 | 63 | 0 | 52.348 |

The official catalog tiles intersect 851.248 km² of the 890.668 km² within the district boundaries. Sealed geometry tiles account for 262.683 km² and indexed signed city shards for 17.115 km². The JSON proof lists the exact pending catalog tiles in all twelve districts.

## Detached worker result and future admission

LoD2_384_5824 and LoD2_384_5825 have now sealed in the authoritative writer. All ten data and checkpoint files match the detached run byte for byte. Both proofs pin the same active geometry plan and exact official ZIPs.

A future coordinator can admit detached results after establishing exclusive authority over a new output epoch or an explicitly approved migration. It should verify all preceding checkpoints in order, replay the authoritative prefix and gap identity rows, and prove that the real intervening IDs and classes cannot change the pending output. The original `restore_tile()` already checks official source, artifact and checkpoint hashes and applies accepted identities in order. A lightweight fixture seeded the actual 854-row historical prefix into two disposable indexes, then restored the two historical tiles from the authoritative and detached roots. Both produced the same 903-row ordered identity table and exact tile hashes. Runtime, input and code fingerprints still belong in the plan. The running geometry writer and MLOD follower retain their current ownership.
