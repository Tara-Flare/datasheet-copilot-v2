# TPS7A02 Live LLM Evaluation (E0–E3)

## 1. Scope and Safety

This document summarizes four real-LLM evaluation stages executed against the
standalone V2 project at HEAD `e4aa119`:

- **E0**: first single-parameter live run (`dropout_voltage`), cold PDF cache.
- **E1**: single-parameter live run after task-state/evidence/prompt hardening, warm cache.
- **E2**: six-MVP-parameter live run, `max_parallel_workers=1`.
- **E3**: six-MVP-parameter live run, `max_parallel_workers=3`.

Constraints observed:

- Real provider and real API only; no Fake Client.
- No historical Candidate and no offline reference used as model input.
- E0/E1 historical run directories were not modified.
- No source, Gold, or V1 repository changes.
- No Git commit, push, Tag, or force push in this round.
- E2 and E3 were each executed exactly once.
- E2 and E3 used independent run IDs, run directories, checkpoints, budget ledgers, and business databases.
- HITL was not auto-approved. Neither E2 nor E3 entered HITL.

The offline 14-record fixture is a **regression reference**, not human-frozen Gold.

## 2. Environment and Configuration

| Item | Value |
|---|---|
| Project | `datasheet-copilot-v2` |
| HEAD | `e4aa119f428db04bb7bc5060ce74a35ecaf4e56e` |
| Model | `deepseek-v4-1-flash-261017` |
| Provider | Volcengine-compatible endpoint |
| Skill | `ldo@0.1.1` |
| Prompt | `2` |
| PDF | `data/samples/TPS7A02.pdf` |
| PDF SHA-256 | `ed213c153f1db84762558fcac2ff9752e322151a1d44672cf554988b860cebc8` |
| PDF Ingest cache | `data/cache/docling` |
| Local Agent limits | 6 model requests, 10 tool calls, 2048 max tokens, 2 repair rounds |
| Retry policy | max 2 retries, base 0.5 s, max delay 8 s, jitter 0.2 |

Global budget was recorded before each run:

- E2: 30 model requests, 60 tool calls, 200,000 tokens, 1,200 s, 3 retries.
- E3: same per-run limits.
- Combined experiment ceiling: 60 model requests and 400,000 tokens.

## 3. E0–E3 Overview

| Exp | Mode | Params | Status | Candidates | Validated | Requests | Tokens | Retries | LLM phase | Wall | PDF cache | Committed |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| E0 | serial, worker=1 | dropout | succeeded | 14 | 14 | 3 | 10,305 | 0 | 6.955 s | ~202 s | miss | 14 |
| E1 | serial, worker=1 | dropout | succeeded | 14 | 14 | 3 | 12,807 | 0 | 6.792 s | 15.608 s | hit | 14 |
| E2 | serial, worker=1 | six MVP | partially_succeeded | 22 | 16 | 20 | 71,087 | 0 | 30.351 s | 39.825 s | hit | 16 |
| E3 | parallel, worker=3 | six MVP | partially_succeeded | 24 | 16 | 19 | 66,083 | 0 | 11.090 s | 19.887 s | hit | 16 |

E2/E3 exit code was `2` (`partially_succeeded`), which reflects mixed extraction
quality, not an engineering crash. Both runs completed Gate, Commit, and Export.

Run IDs:

| Exp | Run ID |
|---|---|
| E0 | `tps7a02-dropout-live-20261205T020238Z` |
| E1 | `tps7a02-dropout-e1-live-20261205T031455Z` |
| E2 | `tps7a02-sixparam-e2-seq-live-20261205T032750Z` |
| E3 | `tps7a02-sixparam-e3-par-live-20261205T032927Z` |

## 4. Budget Consumption

| Item | E2 | E3 | Combined | Ceiling |
|---|---:|---:|---:|---:|
| Model requests | 20 / 30 | 19 / 30 | 39 | 60 |
| Tokens | 71,087 / 200,000 | 66,083 / 200,000 | 137,170 | 400,000 |
| Tool calls | 22 / 60 | 20 / 60 | 42 | — |
| Retries | 0 / 3 | 0 / 3 | 0 | — |
| Budget exhausted | no | no | no | — |
| Overage tokens | 0 | 0 | 0 | — |
| Uncertain usage | 0 | 0 | 0 | — |

The experiment ceiling was respected. No budget was appended and no rerun was
performed.

## 5. E2 Per-Parameter Results

| Run | Parameter | Task | Cand. | Validated | Repair rounds/actions | Requests | Tools | Tokens | Latency | Gate eligible | Gate rejected | Gate hard-fail | Committed | Skipped |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| E2 | dropout_voltage | succeeded | 14 | 14 | 1 / 14 | 3 | 3 | 12205 | 6.520s | 14 | 0 | 0 | 14 | 0 |
| E2 | input_voltage | failed | 2 | 0 | 0 / 0 | 4 | 4 | 13639 | 5.596s | 0 | 2 | 0 | 0 | 2 |
| E2 | output_current | failed | 0 | 0 | 0 / 0 | 4 | 5 | 14685 | 5.528s | 0 | 0 | 1 | 0 | 1 |
| E2 | output_voltage | failed | 2 | 0 | 0 / 0 | 3 | 4 | 11256 | 3.975s | 0 | 2 | 0 | 0 | 2 |
| E2 | quiescent_current | failed | 2 | 0 | 0 / 0 | 3 | 3 | 9731 | 4.176s | 0 | 2 | 0 | 0 | 2 |
| E2 | shutdown_current | succeeded | 2 | 2 | 0 / 0 | 3 | 3 | 9571 | 3.823s | 2 | 0 | 0 | 2 | 0 |

Repair detail:

- `dropout_voltage`: 1 round, 14 deterministic conditions repairs. The model
  added `IOUT = 200 mA` from the footnote; the repair restored the source-row
  condition exactly, then all 14 candidates validated.
- Other parameters: 0 repair rounds.

HITL:

```text
review_required = false
review_state   = none
review_batch   = []
```

## 6. E3 Per-Parameter Results

| Run | Parameter | Task | Cand. | Validated | Repair rounds/actions | Requests | Tools | Tokens | Latency | Gate eligible | Gate rejected | Gate hard-fail | Committed | Skipped |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| E3 | dropout_voltage | succeeded | 14 | 14 | 1 / 14 | 3 | 3 | 12205 | 6.560s | 14 | 0 | 0 | 14 | 0 |
| E3 | input_voltage | failed | 2 | 0 | 0 / 0 | 4 | 4 | 13695 | 5.628s | 0 | 2 | 0 | 0 | 2 |
| E3 | output_current | failed | 2 | 0 | 0 / 0 | 3 | 4 | 10374 | 4.056s | 0 | 2 | 0 | 0 | 2 |
| E3 | output_voltage | failed | 2 | 0 | 0 / 0 | 3 | 3 | 9732 | 3.875s | 0 | 2 | 0 | 0 | 2 |
| E3 | quiescent_current | failed | 2 | 0 | 0 / 0 | 3 | 3 | 10515 | 4.282s | 0 | 2 | 0 | 0 | 2 |
| E3 | shutdown_current | succeeded | 2 | 2 | 0 / 0 | 3 | 3 | 9562 | 4.141s | 2 | 0 | 0 | 2 | 0 |

Repair detail:

- `dropout_voltage`: 1 round, 14 deterministic conditions repairs, same as E2.
- Other parameters: 0 repair rounds.

HITL:

```text
review_required = false
review_state   = none
review_batch   = []
```

## 7. Candidate Details (E2 and E3)

All evidence/candidate part numbers are `TPS7A02`. `—` means the field was null
or no evidence of that kind was bound.

| Run | Parameter | Part | Value | Unit | Type | Test conditions | Row evidence | Footnote | Validator |
|---|---|---|---|---|---:|---|---|---|---|---|
| E2 | dropout_voltage | TPS7A02 | 1050 | mV | max | TJ = -40°C to +85°C \| 0.8 V ≤ VOUT < 1.0 V | ev-t9-r18 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 790 | mV | max | TJ = -40°C to +85°C \| 1.0 V ≤ VOUT < 1.2 V | ev-t9-r19 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 650 | mV | max | TJ = -40°C to +85°C \| 1.2 V ≤ VOUT < 1.5 V | ev-t9-r20 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 490 | mV | max | TJ = -40°C to +85°C \| 1.5 V ≤ VOUT < 1.8 V | ev-t9-r21 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 400 | mV | max | TJ = -40°C to +85°C \| 1.8 V ≤ VOUT < 2.5 V | ev-t9-r22 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 310 | mV | max | TJ = -40°C to +85°C \| 2.5 V ≤ VOUT < 3.3 V | ev-t9-r23 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 270 | mV | max | TJ = -40°C to +85°C \| 3.3 V ≤ VOUT ≤ 5.0 V | ev-t9-r24 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 1100 | mV | max | TJ = -40°C to +125°C \| 0.8 V ≤ VOUT < 1.0 V | ev-t9-r25 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 850 | mV | max | TJ = -40°C to +125°C \| 1.0 V ≤ VOUT < 1.2 V | ev-t9-r26 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 700 | mV | max | TJ = -40°C to +125°C \| 1.2 V ≤ VOUT < 1.5 V | ev-t9-r27 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 560 | mV | max | TJ = -40°C to +125°C \| 1.5 V ≤ VOUT < 1.8 V | ev-t9-r28 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 450 | mV | max | TJ = -40°C to +125°C \| 1.8 V ≤ VOUT < 2.5 V | ev-t9-r29 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 360 | mV | max | TJ = -40°C to +125°C \| 2.5 V ≤ VOUT < 3.3 V | ev-t9-r30-f0 | ev-fn-fn-p7-4 | validated |
| E2 | dropout_voltage | TPS7A02 | 310 | mV | max | TJ = -40°C to +125°C \| 3.3 V ≤ VOUT ≤ 5.0 V | ev-t9-r30-f1 | ev-fn-fn-p7-4 | validated |
| E2 | input_voltage | TPS7A02 | 1.5 | V | min | over operating junction temperature range (unless otherwise noted) | ev-t7-r0 | — | invalid |
| E2 | input_voltage | TPS7A02 | 6.0 | V | max | over operating junction temperature range (unless otherwise noted) | ev-t7-r0 | — | invalid |
| E2 | output_voltage | TPS7A02 | 0.8 | V | min | — | ev-t7-r2 | — | invalid |
| E2 | output_voltage | TPS7A02 | 5.0 | V | max | — | ev-t7-r2 | — | invalid |
| E2 | quiescent_current | TPS7A02 | 25 | nA | typ | IOUT = 0 mA; TJ = 25°C | ev-t9-r8 | — | invalid |
| E2 | quiescent_current | TPS7A02 | 46 | nA | max | IOUT = 0 mA; TJ = 25°C | ev-t9-r8 | — | invalid |
| E2 | shutdown_current | TPS7A02 | 3 | nA | typ | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | ev-t9-r14 | — | validated |
| E2 | shutdown_current | TPS7A02 | 10 | nA | max | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | ev-t9-r14 | — | validated |
| E3 | dropout_voltage | TPS7A02 | 1050 | mV | max | TJ = -40°C to +85°C \| 0.8 V ≤ VOUT < 1.0 V | ev-t9-r18 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 790 | mV | max | TJ = -40°C to +85°C \| 1.0 V ≤ VOUT < 1.2 V | ev-t9-r19 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 650 | mV | max | TJ = -40°C to +85°C \| 1.2 V ≤ VOUT < 1.5 V | ev-t9-r20 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 490 | mV | max | TJ = -40°C to +85°C \| 1.5 V ≤ VOUT < 1.8 V | ev-t9-r21 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 400 | mV | max | TJ = -40°C to +85°C \| 1.8 V ≤ VOUT < 2.5 V | ev-t9-r22 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 310 | mV | max | TJ = -40°C to +85°C \| 2.5 V ≤ VOUT < 3.3 V | ev-t9-r23 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 270 | mV | max | TJ = -40°C to +85°C \| 3.3 V ≤ VOUT ≤ 5.0 V | ev-t9-r24 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 1100 | mV | max | TJ = -40°C to +125°C \| 0.8 V ≤ VOUT < 1.0 V | ev-t9-r25 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 850 | mV | max | TJ = -40°C to +125°C \| 1.0 V ≤ VOUT < 1.2 V | ev-t9-r26 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 700 | mV | max | TJ = -40°C to +125°C \| 1.2 V ≤ VOUT < 1.5 V | ev-t9-r27 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 560 | mV | max | TJ = -40°C to +125°C \| 1.5 V ≤ VOUT < 1.8 V | ev-t9-r28 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 450 | mV | max | TJ = -40°C to +125°C \| 1.8 V ≤ VOUT < 2.5 V | ev-t9-r29 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 360 | mV | max | TJ = -40°C to +125°C \| 2.5 V ≤ VOUT < 3.3 V | ev-t9-r30-f0 | ev-fn-fn-p7-4 | validated |
| E3 | dropout_voltage | TPS7A02 | 310 | mV | max | TJ = -40°C to +125°C \| 3.3 V ≤ VOUT ≤ 5.0 V | ev-t9-r30-f1 | ev-fn-fn-p7-4 | validated |
| E3 | input_voltage | TPS7A02 | 1.5 | V | min | over operating junction temperature range (unless otherwise noted) | ev-t7-r0 | — | invalid |
| E3 | input_voltage | TPS7A02 | 6.0 | V | max | over operating junction temperature range (unless otherwise noted) | ev-t7-r0 | — | invalid |
| E3 | output_current | TPS7A02 | 200 | mA | max | — | ev-t7-r3 | — | invalid |
| E3 | output_current | TPS7A02 | 0 | mA | min | — | ev-t7-r3 | — | invalid |
| E3 | output_voltage | TPS7A02 | 0.8 | V | min | — | ev-t7-r2 | — | invalid |
| E3 | output_voltage | TPS7A02 | 5.0 | V | max | — | ev-t7-r2 | — | invalid |
| E3 | quiescent_current | TPS7A02 | 25 | nA | typ | IOUT = 0 mA \| TJ = 25°C | ev-t9-r8 | — | invalid |
| E3 | quiescent_current | TPS7A02 | 46 | nA | max | IOUT = 0 mA \| TJ = 25°C | ev-t9-r8 | — | invalid |
| E3 | shutdown_current | TPS7A02 | 3 | nA | typ | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | ev-t9-r14 | — | validated |
| E3 | shutdown_current | TPS7A02 | 10 | nA | max | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | ev-t9-r14 | — | validated |

Notes:

- `dropout_voltage` has 14 rows in both E2 and E3, covering the two temperature
  ranges and all VOUT bands.
- `310 mV` appears twice under different temperature/VOUT conditions; it is not
  a duplicate.
- Row 30 is bound to logical fragments: `ev-t9-r30-f0` for `360 mV` and
  `ev-t9-r30-f1` for `310 mV` in the `-40°C to +125°C` range.
- `shutdown_current` rows carry no footnote marker, so no footnote evidence is
  expected.
- E2 `output_current` produced no candidate because the model final response was
  `CANDIDATE_INVALID` (JSON/schema failure), not an API failure.
- E3 `output_current` produced `0 mA` and `200 mA` candidates from `ev-t7-r3`,
  but both were invalid due `PARAMETER_ROW_MISMATCH`.

## 8. Tool Paths

| Run | Parameter | Tool calls |
|---|---|---|
| E2 | dropout_voltage | search_tables({"query":"dropout voltage"}) [15.320ms]<br>search_sections({"query":"dropout voltage"}) [26.039ms]<br>read_table({"table_id":9,"row_start":17,"row_end":33}) [31.022ms] |
| E2 | input_voltage | search_tables({"query":"input voltage range operating"}) [34.035ms]<br>search_tables({"query":"recommended operating conditions VIN"}) [8.350ms]<br>read_table({"table_id":7,"row_indices":[0,1,2,3,4]}) [29.408ms]<br>search_sections({"query":"Recommended Operating Conditions","page_start":5,"page_end":5}) [28.890ms] |
| E2 | output_current | search_tables({"query":"output current"}) [39.169ms]<br>search_tables({"query":"maximum output current"}) [15.687ms]<br>read_table({"table_id":7,"row_start":0,"row_end":8}) [28.958ms]<br>search_sections({"query":"recommended operating conditions output current","page_start":5,"page_end":5}) [4.230ms]<br>read_table({"table_id":5,"row_indices":[0,3]}) [3.508ms] |
| E2 | output_voltage | search_tables({"query":"output voltage"}) [33.840ms]<br>search_tables({"query":"regulated output voltage VOUT"}) [8.274ms]<br>read_table({"table_id":7,"row_indices":[0,1,2,3,4,5]}) [29.774ms]<br>read_table({"table_id":9,"row_indices":[0,1,2,3,4,5,6,7]}) [5.005ms] |
| E2 | quiescent_current | search_tables({"query":"quiescent current"}) [38.542ms]<br>search_tables({"query":"ground current no load"}) [14.309ms]<br>read_table({"table_id":9,"row_start":6,"row_end":12}) [4.255ms] |
| E2 | shutdown_current | search_tables({"query":"shutdown current"}) [34.263ms]<br>search_tables({"query":"quiescent current shutdown EN=0"}) [12.311ms]<br>read_table({"table_id":9,"row_indices":[13,14,15]}) [4.443ms] |
| E3 | dropout_voltage | search_tables({"query":"dropout voltage"}) [22.127ms]<br>search_sections({"query":"dropout voltage"}) [30.884ms]<br>read_table({"table_id":9,"row_start":17,"row_end":33}) [5.804ms] |
| E3 | input_voltage | search_tables({"query":"input voltage range operating"}) [14.561ms]<br>search_tables({"query":"recommended operating conditions VIN"}) [15.522ms]<br>read_table({"table_id":7,"row_indices":[0,1,2,3,4]}) [2.883ms]<br>search_sections({"query":"Recommended Operating Conditions","page_start":5,"page_end":5}) [3.910ms] |
| E3 | output_current | search_tables({"query":"output current"}) [41.790ms]<br>search_tables({"query":"maximum output current"}) [36.771ms]<br>read_table({"table_id":7,"row_start":0,"row_end":8}) [30.071ms]<br>read_table({"table_id":5,"row_start":0,"row_end":6}) [4.224ms] |
| E3 | output_voltage | search_tables({"query":"output voltage"}) [39.061ms]<br>search_tables({"query":"regulated output voltage VOUT"}) [21.879ms]<br>read_table({"table_id":7,"row_start":0,"row_end":6}) [28.506ms] |
| E3 | quiescent_current | search_tables({"query":"quiescent current"}) [39.102ms]<br>search_tables({"query":"ground current IQ"}) [17.510ms]<br>read_table({"table_id":9,"row_start":6,"row_end":18}) [6.596ms] |
| E3 | shutdown_current | search_tables({"query":"shutdown current"}) [25.836ms]<br>search_tables({"query":"quiescent current shutdown EN=0"}) [50.395ms]<br>read_table({"table_id":9,"row_indices":[13,14,15]}) [29.238ms] |

E2 used 22 tool calls and E3 used 20 tool calls. The parallel run did not show
cross-task tool traces; every candidate evidence ID was present in its own
parameter trace.

## 9. Gate and Commit Audit

| Run | Parameter | Eligible | Review | Rejected | Hard-fail | Committed | Skipped |
|---|---|---:|---:|---:|---:|---:|---:|
| E2 | dropout_voltage | 14 | 0 | 0 | 0 | 14 | 0 |
| E2 | input_voltage | 0 | 0 | 2 | 0 | 0 | 2 |
| E2 | output_current | 0 | 0 | 0 | 1 | 0 | 1 |
| E2 | output_voltage | 0 | 0 | 2 | 0 | 0 | 2 |
| E2 | quiescent_current | 0 | 0 | 2 | 0 | 0 | 2 |
| E2 | shutdown_current | 2 | 0 | 0 | 0 | 2 | 0 |
| E3 | dropout_voltage | 14 | 0 | 0 | 0 | 14 | 0 |
| E3 | input_voltage | 0 | 0 | 2 | 0 | 0 | 2 |
| E3 | output_current | 0 | 0 | 2 | 0 | 0 | 2 |
| E3 | output_voltage | 0 | 0 | 2 | 0 | 0 | 2 |
| E3 | quiescent_current | 0 | 0 | 2 | 0 | 0 | 2 |
| E3 | shutdown_current | 2 | 0 | 0 | 0 | 2 | 0 |

Run-level audit:

```text
E2 gate:   total=23 eligible=16 review=0 rejected=6 hard_fail=1
E2 commit: committed=16 skipped=7 conflict=0

E3 gate:   total=24 eligible=16 review=0 rejected=8 hard_fail=0
E3 commit: committed=16 skipped=8 conflict=0
```

Commit audit result: **0 illegal commits, 0 eligible-but-skipped records** in
both runs. Every committed record was Gate-eligible; every rejected/hard-fail
record was skipped. E2's hard-fail record is `output_current` with
`NO_CANDIDATE` / `NO_CANDIDATE_SYSTEM_FAILURE`; it was not persisted.

Persistence and export audit:

| Run | Records | Versions | Evidence rows | Commit attempts | Commit records | CSV bytes | JSON bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| E2 | 16 | 16 | 30 | 1 | 23 | 34,731 | 54,750 |
| E3 | 16 | 16 | 30 | 1 | 24 | 34,731 | 54,750 |

Both runs committed exactly 16 records: 14 `dropout_voltage` and 2
`shutdown_current`. All other candidates were skipped by Gate.

## 10. Evidence Isolation

| Run | Parameter | Candidate evidence IDs | Own trace IDs | Unknown source | Cross-task candidate IDs | Result |
|---|---|---:|---:|---|---|---|
| E2 | dropout_voltage | 15 | 31 | — | — | PASS |
| E2 | input_voltage | 2 | 13 | — | — | PASS |
| E2 | output_current | 0 | 19 | — | — | PASS |
| E2 | output_voltage | 1 | 27 | — | — | PASS |
| E2 | quiescent_current | 1 | 18 | — | — | PASS |
| E2 | shutdown_current | 1 | 13 | — | — | PASS |
| E3 | dropout_voltage | 15 | 31 | — | — | PASS |
| E3 | input_voltage | 2 | 13 | — | — | PASS |
| E3 | output_current | 1 | 22 | — | — | PASS |
| E3 | output_voltage | 1 | 14 | — | — | PASS |
| E3 | quiescent_current | 1 | 23 | — | — | PASS |
| E3 | shutdown_current | 1 | 13 | — | — | PASS |

All 12 parameter runs passed evidence isolation:

- No candidate cited evidence absent from its own task trace.
- No candidate cited evidence known only from another task.
- No evidence cross-talk was detected.
- Shared `DatasheetTools.trace` remained observation-only and did not affect
  task evidence, budget, Gate, or Verdict.

## 11. E2/E3 Consistency and Speedup

Semantic consistency uses normalized values, units, and normalized conditions.

| Parameter | E2 cand. | E3 cand. | E2 validated | E3 validated | Exact candidate match | Evidence match |
|---|---:|---:|---:|---:|---|---|
| dropout_voltage | 14 | 14 | 14 | 14 | YES | YES |
| input_voltage | 2 | 2 | 0 | 0 | YES | YES |
| output_current | 0 | 2 | 0 | 0 | NO | NO |
| output_voltage | 2 | 2 | 0 | 0 | YES | YES |
| quiescent_current | 2 | 2 | 0 | 0 | NO | YES |
| shutdown_current | 2 | 2 | 2 | 2 | YES | YES |

Result: **5 of 6 parameters semantically consistent**.

- `dropout_voltage`: identical 14 candidates and evidence.
- `input_voltage`: identical 2 invalid candidates and evidence.
- `output_voltage`: identical 2 invalid candidates and evidence.
- `quiescent_current`: same values, unit, and evidence; only the condition
  separator differed (`;` vs `|`) and normalized to the same condition.
- `shutdown_current`: identical 2 validated candidates and evidence.
- `output_current`: differs. E2 produced no candidate (`CANDIDATE_INVALID`);
  E3 produced `0 mA` and `200 mA`, both invalid. Neither was committed.

Committed set consistency: both runs committed the same 16 records
(14 `dropout_voltage` + 2 `shutdown_current`).

Speedup:

| Metric | E2 serial | E3 parallel | Speedup |
|---|---:|---:|---:|
| LLM/graph phase | 30.351 s | 11.090 s | **2.737×** |
| Total wall time | 39.825 s | 19.887 s | **2.003×** |

The wall-time speedup is lower because both runs pay a fixed PDF index build /
cache-load cost of about 5.9 s.

## 12. Error Classification

| Category | E2 | E3 | Engineering failure? |
|---|---|---|---|
| API exceptions | 0 | 0 | No |
| Retries | 0 | 0 | No |
| Budget exhaustion / overage | 0 / 0 | 0 / 0 | No |
| Evidence cross-talk | 0 | 0 | No |
| Illegal commit | 0 | 0 | No |
| HITL required | 0 | 0 | No |
| `CANDIDATE_INVALID` | 1 (`output_current`) | 0 | No; model output quality |
| Invalid candidates | 6 | 8 | No; extraction/validation quality |
| Deterministic repair | 14 actions (`dropout`) | 14 actions (`dropout`) | No |

Root causes of the mixed extraction quality:

1. **`input_voltage`**
   - Model cited section evidence `ev-sec-sec-p5-1`, which is not an allowed
     evidence kind.
   - Table 7 row evidence has no canonical `parameter_name`, so
     `PARAMETER_ROW_MISMATCH` is raised even though the row is the VIN row.
   - Conditions came from the section header rather than the row, producing
     `CONDITION_NOT_IN_EVIDENCE`.

2. **`output_voltage`**
   - Correct source row `ev-t7-r2` was cited, but table 7 row evidence lacks a
     canonical parameter name, so `PARAMETER_ROW_MISMATCH` is raised.

3. **`quiescent_current`**
   - Correct ground-current row `ev-t9-r8` was cited, but the row name
     `IGND | Ground current` does not contain the requested tokens
     `quiescent_current`, producing `PARAMETER_ROW_MISMATCH`.

4. **`output_current`**
   - E2 final JSON/schema was invalid.
   - E3 cited the correct `IOUT` row `ev-t7-r3`, but table 7 parameter identity
     is not populated, so both candidates were rejected.

5. **`dropout_voltage`**
   - Model added `IOUT = 200 mA` from footnote `(4)` to the row conditions.
   - Deterministic conditions repair removed the extra footnote-derived text
     and matched the source row, after which all 14 validated.

6. **`shutdown_current`**
   - Both candidates validated without repair.

No error was classified as an engineering fault.

## 13. Dropout Reference Comparison (E0–E3)

The dropout offline fixture is a regression reference, not Gold.

| Run | Reference count | Run count | Missing | Extra | Duplicate | Exact multiset |
|---|---:|---:|---:|---:|---:|---|
| E0 | 14 | 14 | 0 | 0 | 0 | YES |
| E1 | 14 | 14 | 0 | 0 | 0 | YES |
| E2 | 14 | 14 | 0 | 0 | 0 | YES |
| E3 | 14 | 14 | 0 | 0 | 0 | YES |

E2/E3 dropout evidence uses row 30 fragments (`ev-t9-r30-f0`/`ev-t9-r30-f1`),
which is more precise than the reference's merged `ev-t9-r30` row.

No offline reference exists for the other five parameters in this fixture, so
their quality is assessed only by Validator/Gate/Commit and manual spot checks.

## 14. Remaining Issues and Next Optimizations

1. **Table 7 parameter identity**
   - Simple two-column tables currently produce row evidence without a
     canonical `parameter_name`, causing false `PARAMETER_ROW_MISMATCH` for
     `input_voltage`, `output_voltage`, and `output_current`.
   - Recommendation: derive row parameter identity from the leading columns or
     apply Skill aliases before mismatch rejection.

2. **Quiescent vs ground-current identity**
   - `IGND | Ground current` should map to `quiescent_current` when the
     no-load/enabled conditions are met.
   - Recommendation: add a provisional identity/alias rule or a validator
     mapping, without silently accepting all ground-current rows.

3. **Over-citation of section evidence**
   - `input_voltage` cited a section evidence ID, which the hard evidence policy
     rejects.
   - Recommendation: prompt/tool output should distinguish “supporting section”
     from “value row”; alternatively allow section evidence only as an
     auxiliary reference while still requiring a table row.

4. **Output schema robustness**
   - E2 `output_current` ended in `CANDIDATE_INVALID`.
   - Recommendation: add one bounded JSON/schema repair attempt before declaring
     system failure, while preserving the current budget and no-auto-approval
     rules.

5. **Per-parameter telemetry persistence**
   - The product checkpoint does not persist per-task token/request counts.
   - This evaluation used an observation-only process shim outside the repo.
   - Recommendation: persist AgentResult request/token/latency metrics per task.

6. **Parallel wall-time efficiency**
   - LLM phase speedup was 2.737×, but wall speedup was 2.003× because of the
     fixed PDF index/cache load.
   - Recommendation: cache the built index/evidence store or overlap ingest with
     task setup.

7. **Validator strictness vs extraction quality**
   - Several failures are validator identity-binding issues rather than wrong
     numeric values. Do not treat Validator pass rate as Gold accuracy.
   - Recommendation: separate “value wrong” from “row identity unavailable” in
     error taxonomy and reporting.

## 15. Artifacts

### E0

```text
<RUNS_ROOT>/tps7a02-dropout-live-20261205T020238Z/
```

### E1

```text
<RUNS_ROOT>/tps7a02-dropout-e1-live-20261205T031455Z/
```

### E2

```text
<RUNS_ROOT>/tps7a02-sixparam-e2-seq-live-20261205T032750Z/
├── run.json
├── status.json
├── final_verdict.json
├── tool_calls.json
├── per_parameter.json
├── evidence_isolation.json
├── commit_audit.json
├── sqlite_counts.json
├── agent_telemetry.jsonl
├── budget_plan.json
├── run_command.txt
├── run_timing.txt
├── run_exit_code.txt
├── run.stderr.log
└── state/
    ├── runs.sqlite
    ├── checkpoints.sqlite
    ├── business.sqlite
    ├── budgets.sqlite
    └── exports/
```

### E3

```text
<RUNS_ROOT>/tps7a02-sixparam-e3-par-live-20261205T032927Z/
├── run.json
├── status.json
├── final_verdict.json
├── tool_calls.json
├── per_parameter.json
├── evidence_isolation.json
├── commit_audit.json
├── sqlite_counts.json
├── agent_telemetry.jsonl
├── budget_plan.json
├── run_command.txt
├── run_timing.txt
├── run_exit_code.txt
├── run.stderr.log
└── state/
    ├── runs.sqlite
    ├── checkpoints.sqlite
    ├── business.sqlite
    ├── budgets.sqlite
    └── exports/
```

Combined comparison:

```text
<RUNS_ROOT>/combined_e2_e3.json
```

## 16. Conclusion

Engineering connectivity passed for E2 and E3:

- real six-parameter calls completed;
- parallel execution completed with task-local state;
- no evidence cross-talk or illegal commit was found;
- budget, retries, Gate, Commit, and Export remained bounded and consistent;
- no HITL was triggered.

Extraction quality is mixed:

- `dropout_voltage` and `shutdown_current` are stable and committed;
- `input_voltage`, `output_voltage`, `quiescent_current`, and `output_current`
  expose validator identity-binding and model-output issues;
- the six-parameter path is not yet production-grade for all MVP parameters.

Validator pass rate, serial/parallel consistency, and offline-reference match
rate are **not** Gold accuracy.
