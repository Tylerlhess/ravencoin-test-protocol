# Admit protocol

A candidate build is admitted one stage at a time. `bin/admit.py` writes a JSON record under `results/`. A passing later stage does not fill in a missing earlier one.

Stages, in order: `version-bits`, `unit`, `functional`, `persistent`.

`check_version_bits.py` on one file only catches two deployments sharing a bit inside that file. Before a composition build, run it with `--across` on every candidate `chainparams.cpp`. A collision across files fails even when each file passes alone.

The security and test-triage workflow is a separate record. `admit.py` does not claim that record. The maintainer stores the workflow report next to the suite results and re-runs a stage after a fix.

## What a record must contain

- suite id and stage
- source tree path and `git rev-parse HEAD` of that tree
- protocol repo commit
- command that ran
- exit code
- UTC time
- chain id when the stage touches a chain

`persistent` refuses to run if the chain file's `allow_persistent` is false. `rvn-regtest-compose` stays closed until the version-bit registry says the composition assignment is confirmed.

## Reset

`--reset-chain` is rejected unless `--reset-reason` is a non-empty string. The reason is copied into the record. The datadir is removed only after that check.

## Suites

| Suite | Chain | When it is in scope |
| --- | --- | --- |
| `p2ah` | `rvn-regtest-p2ah` | PR 1283 and the local harness |
| `mineable` | `rvn-regtest-mineable` | PR 1292 alone |
| `rip25` | `rvn-regtest-rip25` | PR 1330 alone |
| `baseline-assets` | `rvn-regtest-p2ah` | Every candidate, after its own suite, to show existing asset rules still pass |
| `compose` | `rvn-regtest-compose` | After the bit assignment is confirmed |

In-tree tests remain the scenario implementation until a scenario is extracted into this repo. The suite file names the in-tree path. When a scenario moves, the suite file changes and the old path stops being the record.
