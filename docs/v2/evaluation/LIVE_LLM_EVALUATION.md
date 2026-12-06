# TPS7A02 Live LLM Evaluation (E0–E6)

## 1. Scope and Safety

This document summarizes real-LLM evaluation stages executed against the
standalone V2 project, starting from HEAD `e4aa119`, through stage commits
`c31388f` and `e307e33`:

- **E0**: first single-parameter live run (`dropout_voltage`), cold PDF cache.
- **E1**: single-parameter live run after task-state/evidence/prompt hardening, warm cache.
- **E2**: six-MVP-parameter live run, `max_parallel_workers=1`.
- **E3**: six-MVP-parameter live run, `max_parallel_workers=3`.
- **E4**: six-MVP-parameter live run after identity/evidence/schema fixes,
  `max_parallel_workers=3`, committed Skill 0.2.0 / Prompt 3.
- **E5**: six-MVP-parameter live run after condition-inheritance and Repair
  fidelity fixes, `max_parallel_workers=3`, Skill 0.3.0 / Prompt 4.
- **E6**: G3 six-MVP-parameter live acceptance after formal logical-row
  repair, formal Gold freeze and E5 re-evaluation.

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
| E4 | parallel, worker=3 | six MVP | partially_succeeded | 24 | 24 | 18 | 64,448 | 0 | 11.097 s | 20.550 s | hit | 18 |
| E5 | parallel, worker=3 | six MVP | succeeded | 24 | 24 | 19 | 67,613 | 0 | 10.804 s | 19.885 s | hit | 24 |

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


## 17. E4 Live Six-Parameter Run (Post-Fix)

E4 used the stage commit `c31388f`, Skill `0.2.0`, Prompt `3`, the real
`deepseek-v4-1-flash-261017` provider, Worker=3, and the warm PDF cache.

```text
run_id:        tps7a02-sixparam-e4-par-live-20261205T043827Z
run_root:      <RUNS_ROOT>/tps7a02-sixparam-e4-par-live-20261205T043827Z
status:        partially_succeeded
outcome:       mixed_results
review:        not required
exit_code:     2
```

Run-level metrics:

| Metric | E4 |
|---|---:|
| Candidates | 24 |
| Validator validated | 24 |
| Schema Repair attempts | 0 |
| Parameter Repair rounds/actions | 1 / 14 (`dropout_voltage`) |
| Model requests | 18 / 30 |
| Tool calls | 18 / 60 |
| Tokens | 64,448 / 200,000 |
| Retries | 0 / 3 |
| Budget exhausted | no |
| LLM/graph phase | 11.097 s |
| Wall time | 20.550 s |
| PDF cache | hit |
| PDF ingest total | 6,295.350 ms |
| Gate eligible / hard-fail | 18 / 6 |
| Committed | 18 |
| Export records | 18 |

E4 per-parameter results:

| Parameter | Task | Cand. | Validated | Schema Repair | Param Repair | Requests | Tools | Tokens | Latency | Gate | Commit | Isolation |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| dropout_voltage | succeeded | 14 | 14 | 0 | 1 / 14 | 3 | 3 | 13,259 | 6.881 s | 14 eligible | 14 committed | PASS |
| input_voltage | succeeded | 2 | 2 | 0 | 0 | 3 | 3 | 9,872 | 3.813 s | 2 hard-fail | 2 skipped | PASS |
| output_current | succeeded | 2 | 2 | 0 | 0 | 3 | 3 | 9,807 | 3.828 s | 2 hard-fail | 2 skipped | PASS |
| output_voltage | succeeded | 2 | 2 | 0 | 0 | 3 | 3 | 10,056 | 3.630 s | 2 hard-fail | 2 skipped | PASS |
| quiescent_current | succeeded | 2 | 2 | 0 | 0 | 3 | 3 | 10,798 | 3.734 s | 2 eligible | 2 committed | PASS |
| shutdown_current | succeeded | 2 | 2 | 0 | 0 | 3 | 3 | 10,656 | 4.030 s | 2 eligible | 2 committed | PASS |

E4 candidate summary:

| Parameter | Values | Unit | Conditions | Evidence |
|---|---|---|---|---|
| dropout_voltage | 1050, 790, 650, 490, 400, 310, 270, 1100, 850, 700, 560, 450, 360, 310 | mV | two temperature ranges x seven VOUT bands | row evidence + `ev-fn-fn-p7-4` |
| input_voltage | 1.5 min / 6.0 max | V | null | `ev-t7-r0` |
| output_current | 0 min / 200 max | mA | null | `ev-t7-r3` |
| output_voltage | 0.8 min / 5.0 max | V | null | `ev-t7-r2` |
| quiescent_current | 25 typ / 46 max | nA | IOUT = 0 mA; TJ = 25°C | `ev-t9-r8` |
| shutdown_current | 3 typ / 10 max | nA | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | `ev-t9-r14` |

E4 Gate/Commit audit:

```text
gate total=24 eligible=18 review=0 rejected=0 hard_fail=6
commit committed=18 skipped=6 conflict=0
illegal_commit=0
eligible_but_skipped=0
```

All six parameter tasks succeeded at the Validator/task level. Gate hard-failed
six records with `CONDITIONS_MISSING`:

- input_voltage min/max
- output_current min/max
- output_voltage min/max

These rows come from the Recommended Operating Conditions table, whose source
rows have no row-local conditions. E4's model output omitted the section-level
condition. Gate correctly refused to commit records without required
conditions.

E4 persistence:

```text
documents:                   1
parameter_records:          18
parameter_record_versions:  18
parameter_record_evidence:  32
commit_attempts:             1
commit_records:             24
CSV:                        37,729 bytes
JSON:                       59,890 bytes
```

## 18. E4 vs E3

| Metric | E3 | E4 |
|---|---:|---:|
| Candidates | 24 | 24 |
| Validator validated | 16 | 24 |
| Gate eligible | 16 | 18 |
| Gate hard-fail | 0 | 6 |
| Gate rejected | 8 | 0 |
| Committed | 16 | 18 |
| Export records | 16 | 18 |
| Model requests | 19 | 18 |
| Tool calls | 20 | 18 |
| Tokens | 66,083 | 64,448 |
| Retries | 0 | 0 |
| LLM/graph phase | 11.090 s | 11.097 s |
| Wall time | 19.887 s | 20.550 s |
| PDF cache | hit | hit |
| HITL | none | none |
| Evidence cross-talk | 0 | 0 |
| Illegal commit | 0 | 0 |

Parameter-level comparison:

- `dropout_voltage`: same 14 values and evidence; 14/14 validated and committed
  in both. Repair remains 1 round / 14 condition actions.
- `input_voltage`: same values and evidence. E3 carried the section-level
  condition, E4 did not; E4 Gate hard-failed both records.
- `output_current`: same values and evidence. E3 was invalid under the old
  identity rule; E4 validated but Gate hard-failed for missing conditions.
- `output_voltage`: same values and evidence. E3 invalid; E4 validated but Gate
  hard-failed for missing conditions.
- `quiescent_current`: same values and evidence. E3 invalid; E4 validated and
  committed.
- `shutdown_current`: same values and evidence; 2/2 validated and committed in
  both.

Committed set:

```text
E3: 14 dropout + 2 shutdown = 16
E4: 14 dropout + 2 quiescent + 2 shutdown = 18
```

E4 is not a Gold evaluation. Only dropout has the 14-record offline regression
reference; the other parameters are assessed by Validator, Gate, Commit, and
manual review.

## 19. E4 Remaining Issues

1. **Missing Recommended Operating Conditions context**
   - E4's model omitted the section-level condition for input/output voltage and
     output current.
   - Gate correctly hard-failed those six records with `CONDITIONS_MISSING`.
   - This is extraction quality / condition-contract work, not an engineering
     crash.

2. **Dropout condition text normalization**
   - E4's model placed the entire footnote sentence into `test_conditions`.
   - Deterministic Repair restored the row condition and retained the footnote
     evidence `ev-fn-fn-p7-4`, but the `test_conditions` string no longer
     contains the explicit `IOUT = 200 mA` clause.
   - The necessary measurement condition remains available in the committed
     footnote evidence, but the condition string should preserve supported
     footnote atoms in a future iteration.

3. **Schema Repair was not exercised live**
   - E4 had 0 Schema Repair attempts.
   - The one-request, no-tool Schema Repair path is covered by offline tests but
     still needs a live provider-format failure to validate end-to-end.

4. **E4 remains partial**
   - 24/24 Validator-validated, but 18/24 committed.
   - Do not treat Validator pass rate as Gold accuracy.


## 20. E5 Final Live Six-Parameter Acceptance

E5 used commit `e307e33`, Skill `0.3.0`, Prompt `4`, the real
`deepseek-v4-1-flash-261017` provider, Worker=3, and the warm PDF cache.

```text
run_id:        tps7a02-sixparam-e5-par-live-20261205T051814Z
run_root:      <RUNS_ROOT>/tps7a02-sixparam-e5-par-live-20261205T051814Z
status:        succeeded
outcome:       records_found
review:        not required
exit_code:     0
```

Run metrics:

| Metric | E5 |
|---|---:|
| Candidates | 24 |
| Validator validated | 24 |
| Schema Repair attempts | 1 |
| Parameter Repair rounds/actions | 3 / 6 |
| Model requests | 19 / 30 |
| Tool calls | 18 / 60 |
| Tokens | 67,613 / 200,000 |
| Retries | 0 / 3 |
| Budget exhausted | no |
| LLM/graph phase | 10.804 s |
| Wall time | 19.885 s |
| PDF cache | hit |
| PDF ingest total | 6,113.011 ms |
| Gate eligible / hard-fail | 24 / 0 |
| Committed | 24 |
| Export records | 24 |

E5 per-parameter results:

| Parameter | Task | Cand. | Validated | Schema Repair | Param Repair | Requests | Tools | Tokens | Latency | Gate | Commit | Isolation |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| dropout_voltage | succeeded | 14 | 14 | 0 | 0 / 0 | 3 | 2 | 11,021 | 6.261 s | 14 eligible | 14 committed | PASS |
| input_voltage | succeeded | 2 | 2 | 0 | 1 / 2 | 3 | 3 | 9,971 | 4.144 s | 2 eligible | 2 committed | PASS |
| output_current | succeeded | 2 | 2 | 1 | 1 / 2 | 4 | 4 | 15,645 | 5.650 s | 2 eligible | 2 committed | PASS |
| output_voltage | succeeded | 2 | 2 | 0 | 1 / 2 | 3 | 3 | 10,304 | 3.962 s | 2 eligible | 2 committed | PASS |
| quiescent_current | succeeded | 2 | 2 | 0 | 0 / 0 | 3 | 3 | 11,014 | 3.757 s | 2 eligible | 2 committed | PASS |
| shutdown_current | succeeded | 2 | 2 | 0 | 0 / 0 | 3 | 3 | 9,658 | 3.972 s | 2 eligible | 2 committed | PASS |

E5 candidate summary:

| Parameter | Values | Unit | Conditions | Evidence |
|---|---|---|---|---|
| dropout_voltage | 1050, 790, 650, 490, 400, 310, 270, 1100, 850, 700, 560, 450, 360, 310 | mV | two temperature ranges x seven VOUT bands + IOUT = 200 mA | row evidence + `ev-fn-fn-p7-4` |
| input_voltage | 1.5 min / 6.0 max | V | over operating junction temperature range (unless otherwise noted) | `ev-t7-r0` |
| output_current | 200 max / 0 min | mA | over operating junction temperature range (unless otherwise noted) | `ev-t7-r3` |
| output_voltage | 0.8 min / 5.0 max | V | over operating junction temperature range (unless otherwise noted) | `ev-t7-r2` |
| quiescent_current | 25 typ / 46 max | nA | IOUT = 0 mA; TJ = 25°C | `ev-t9-r8` |
| shutdown_current | 3 typ / 10 max | nA | VEN = 0 V, 1.5 V ≤ VIN ≤ 5.0 V, TJ = 25°C | `ev-t9-r14` |

E5 Gate / Commit / Export:

```text
gate total=24 eligible=24 review=0 rejected=0 hard_fail=0
commit status=committed committed=24 skipped=0 conflict=0
export status=exported records=24
illegal_commit=0
eligible_but_skipped=0
```

E5 persistence:

```text
documents:                   1
parameter_records:          24
parameter_record_versions:  24
parameter_record_evidence:  38
commit_attempts:             1
commit_records:             24
CSV:                        46,705 bytes
JSON:                       75,028 bytes
```

### Dropout condition fidelity

All 14 committed dropout records contain:

```text
IOUT = 200 mA
```

SQLite `test_conditions` contains the clause for all 14 records; CSV and JSON
exports contain it for all 14 records; all 14 records retain footnote evidence
`ev-fn-fn-p7-4`.

### Live Schema Repair

E5 exercised the bounded Schema Repair once on `output_current`:

- one repair request
- `tool_choice = "none"`
- no new tool calls
- no new evidence IDs
- request/token accounting included in the run budget
- final `output_current` candidates validated and committed

## 21. E3 / E4 / E5 Comparison

| Metric | E3 | E4 | E5 |
|---|---:|---:|---:|
| Candidates | 24 | 24 | 24 |
| Validator validated | 16 | 24 | 24 |
| Gate eligible | 16 | 18 | 24 |
| Gate hard-fail | 0 | 6 | 0 |
| Gate rejected | 8 | 0 | 0 |
| Committed | 16 | 18 | 24 |
| Export records | 16 | 18 | 24 |
| Model requests | 19 | 18 | 19 |
| Tool calls | 20 | 18 | 18 |
| Tokens | 66,083 | 64,448 | 67,613 |
| Param Repair actions | 14 | 14 | 6 |
| Schema Repair attempts | 0 | 0 | 1 |
| Retries | 0 | 0 | 0 |
| LLM/graph phase | 11.090 s | 11.097 s | 10.804 s |
| Wall time | 19.887 s | 20.550 s | 19.885 s |
| PDF cache | hit | hit | hit |
| HITL | none | none | none |
| Evidence cross-talk | 0 | 0 | 0 |
| Illegal commit | 0 | 0 | 0 |

Interpretation:

- E3 exposed identity/evidence defects.
- E4 fixed identity/evidence and reached 24/24 Validator validation, but Gate
  correctly blocked 6 records without required conditions.
- E5 added evidence-backed condition inheritance and Repair fidelity:
  - 24/24 committed;
  - Dropout retains `IOUT = 200 mA`;
  - ROC rows inherit the section-level operating-temperature condition;
  - one live Schema Repair was bounded and successful;
  - no evidence cross-talk, illegal commit, HITL, retry, or budget overrun.

E5 value/unit/evidence sets match E4 for all 24 candidates. E5 adds the missing
conditions and the Dropout footnote measurement condition; it does not change
the extracted numeric values.

E5 is still not a Gold evaluation. Only dropout has the 14-record offline
regression reference. Validator/Gate/Commit success is not Gold accuracy.

## 22. E5 Remaining Risks

1. **Section-condition provenance**
   - The inherited ROC condition is stored in `test_conditions`; the table-row
     EvidenceRef is stored in the record. The section EvidenceRef is used as
     context but is not appended as a separate candidate evidence row.
   - This is traceable through the source table section, but a future iteration
     may choose to persist the section EvidenceRef explicitly.

2. **Gold coverage**
   - Only dropout has a 14-record offline reference.
   - The other five parameters are accepted by Validator/Gate/Commit and
     manually spot-checked, not Gold-verified.

3. **Live Schema Repair coverage**
   - E5 exercised one successful live Schema Repair.
   - Failure-mode behavior after the single bounded repair remains covered only
     by offline tests.

4. **Section-condition generalization**
   - The resolver supports row, table/section preamble and cited-footnote
     conditions.
   - PDFs with unusual section/table layouts may still require additional
     parser/condition tests.

5. **Checkpoint compatibility**
   - Skill version is now 0.3.0; older checkpoints are intentionally rejected
     on resume.


## 23. G3 / E6 Development Acceptance

### 23.1 Frozen development Gold

```text
dataset_version: tps7a02-sixparam-gold-g3-20261205
document_id:     doc_ed213c153f1db847
split:           development
records:         25
coverage rows:   126
freeze sha256:   d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0
```

Distribution:

```text
input_voltage       2
output_voltage      2
output_current      2
quiescent_current   3
dropout_voltage    14
shutdown_current    2
```

The 60 nA quiescent-current record is bound to the formal logical fragment
`ev-t9-r9-f0` (`IOUT = 0 mA; TJ = -40°C to +85°C`). The physical merged row
`ev-t9-r9` is retained for historical replay only.

Review provenance: `g3_user_confirmation`; 23 high-risk rows were rechecked by
the same reviewer, not by an invented independent reviewer.

### 23.2 E5 re-evaluation on frozen Gold

Historical E5 physical evidence was mapped to formal logical fragments only
when table/row/value/value_type matched (4 predictions per stage).

| Stage | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |
| validated | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |
| committed | 18 | 6 | 7 | 0.75 | 0.72 | 0.7347 |

Content-level diagnostic (identity + value_type + value + unit):

```text
TP 24, FP 0, FN 1
missing: quiescent_current 60 nA max
```

E5 extracted 24/25 values. The only value miss is the repaired 60 nA record.
Six Table 7 records fail strict conditions because E5 only carried
`over operating junction temperature range`, not the Gold TJ numeric range.

### 23.3 E6 live run

```text
run_id: tps7a02-sixparam-e6-par-live-20261205T141609Z
dir:    /data/data1/sys/jupyter-lab/v2-live-runs/tps7a02-sixparam-e6-par-live-20261205T141609Z
```

Configuration:

```text
worker: 3
local limits: 6 model requests / 10 tool calls / 2048 tokens / 2 repair rounds
budget: 30 model requests / 60 tool calls / 200,000 tokens / 1,200 s / 3 retries
```

Results:

```text
status:      succeeded
outcome:     records_found
review:      none
candidates:  25
validated:   25
committed:   25
exported:    25
```

Resources:

```text
model requests: 18 / 30
tool calls:     17 / 60
tokens:         65,320 / 200,000
retries:        0 / 3
elapsed:        10.236 s
```

Per-parameter:

| Parameter | Candidates | Validated | Committed | Repair rounds/actions |
|---|---:|---:|---:|---:|
| dropout_voltage | 14 | 14 | 14 | 0 / 0 |
| input_voltage | 2 | 2 | 2 | 1 / 2 |
| output_current | 2 | 2 | 2 | 1 / 2 |
| output_voltage | 2 | 2 | 2 | 1 / 2 |
| quiescent_current | 3 | 3 | 3 | 0 / 0 |
| shutdown_current | 2 | 2 | 2 | 0 / 0 |

60 nA acceptance:

```text
value:      60
type:       max
unit:       nA
conditions: IOUT = 0 mA; TJ = -40°C to +85°C
evidence:   ev-t9-r9-f0
```

It is present in Candidate, Validated, Committed and Export, with the same
source hash as frozen Gold.

### 23.4 E6 evaluation

| Stage | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |
| validated | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |
| committed | 19 | 6 | 6 | 0.76 | 0.76 | 0.76 |

Validated field accuracy:

```text
identity    1.0
value_type  1.0
value       1.0
unit        1.0
conditions  0.76
evidence    1.0
```

Content-level diagnostic: 25/25, no missing values.

Gate / commit / export: 25 eligible, 25 committed, 25 exported, 0 conflicts,
0 skipped, 0 HITL. Each worker only cited evidence from its own parameter.

### 23.5 Remaining issue

E6 fully fixed the 60 nA miss and all 25 values/evidence are correct. The
remaining strict gap is six Table 7 records: Validator/Repair inherit the
section statement `over operating junction temperature range` but do not yet
append the same-table TJ numeric range (`TJ = -40°C to 125°C`) that frozen Gold
uses. This is a condition-completeness issue, not a value/extraction error.

### 23.6 G3 artifacts

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g3-20261205T141109Z/gold_build/
/data/data1/sys/jupyter-lab/v2-eval-runs/g3-20261205T141109Z/e5_eval/
/data/data1/sys/jupyter-lab/v2-live-runs/tps7a02-sixparam-e6-par-live-20261205T141609Z/
```

## 24. G4 Unified Specification and Provisional Acceptance

### 24.1 Unified extraction spec

New `docs/v2/evaluation/EXTRACTION_SPEC.md` defines the project as a
Datasheet structured-extraction Agent, not a hardware reasoning system. It
records identity, value, unit, Min/Typ/Max, row conditions, table-header
common conditions, applicable footnotes, variant scope and evidence.

The spec does not require expanding a common-condition reference into another
parameter row's numeric value. This changes the Table 7 interpretation: the
common condition `over operating junction temperature range` is kept as
written; the TJ row value is not copied into every input/output/current row.

### 24.2 G4 Gold candidate

```text
dataset_version: tps7a02-sixparam-gold-g4-candidate-20261205
parent G3 freeze: d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0
records: 25
changed records: 6
freeze: not_frozen
review status: pending
```

Only the six Table 7 input/output/output-current records changed: the expanded
`TJ = -40°C to 125°C` clause was removed; the common condition remains. The G3
frozen Gold is unchanged.

### 24.3 Provisional E5/E6 evaluation

Candidate is not confirmed or frozen; results are provisional.

| Run | Stage | TP | FP | FN | Precision | Recall | F1 |
|---|---|---:|---:|---:|---:|---:|---:|
| E5 | candidate/validated/committed | 24 | 0 | 1 | 1.0 | 0.96 | 0.9796 |
| E6 | candidate/validated/committed | 25 | 0 | 0 | 1.0 | 1.0 | 1.0 |

E5 still only misses the historical 60 nA value. E6 has no missing or extra
records and all field accuracies are 1.0.

### 24.4 Committed field diagnostic fix

The G3 Committed field diagnostic anomaly was caused by order-sensitive `zip`
pairing inside `field_views`, not by PredictionAdapter. Committed records now
link by a stable signature excluding the diagnosed field; Committed field
accuracy returns to 1.0. Official strict P/R/F1 was already based on maximum
bipartite matching and was not affected.

### 24.5 Held-out packages

Three source-only review packages were regenerated/updated:

| Document | Review rows | Draft rows |
|---|---:|---:|
| MCP1700 | 10 | 18 |
| SPX3819 | 42 | 61 |
| TLV702 | 30 | 45 |

They include page/table/row evidence, raw row text, common conditions, row
conditions, applicable footnotes, effective conditions, exclusion reasons and
QC flags for variant scope, merged cells, cross-page continuation, missing
units/conditions and multi-value cells. All rows remain `unreviewed`; no Gold
or Candidate answers are included.

ZIP:

```text
/data/data1/sys/jupyter-lab/v2-eval-runs/g4-20261205T154105Z/g4_holdout_review_packages.zip
```

No held-out extraction experiment was run.

## 25. G5 Held-out Cross-Device Evaluation

### 25.1 Frozen Gold

Three held-out Gold datasets were confirmed, audited and frozen:

| Document | Records | Dataset version | Freeze SHA256 |
|---|---:|---|---|
| MCP1700 | 10 | `mcp1700-sixparam-gold-g5-20261206` | `69d41952b79c5c48851d4fc766ae75de499b8e10bdc54bbd5b32cab5141c41d1` |
| SPX3819 | 12 | `spx3819-sixparam-gold-g5-20261206` | `1cd4f4dedcfd8ae007bcafb3268189acc24b7e1ff531d9fc5e2e96921c26f4c9` |
| TLV702 | 15 | `tlv702-sixparam-gold-g5-20261206` | `e775f344e2d2c06bcebb6902102f890a85f8460d489814b4ef7c23274fe07da7` |

Combined manifest SHA256:

```text
87df2efc3c205f0cd95d23e7537abb7c2249119e910b7736dbcf7b747ec48d26
```

Coverage: 288 scopes = 12 `complete`, 24 `confirmed_absent`, 252
`out_of_scope`; no `partial` or `unannotated` scope.

A final data-quality audit added the MCP1700 Dropout row-level
`VR > 2.5V` / `VR < 2.5V` conditions and the TLV702 Dropout footnote evidence,
then re-froze the Gold. The Agent only reads PDFs, so the live runs were not
rerun; all reported metrics use the final freeze.

### 25.2 Live runs

All three runs used the G4 Agent baseline without changes to Agent, Prompt,
Skill, Validator, Repair or Gate.

| Document | Run ID | Status | HITL | Candidates | Validated | Requests | Tokens | Wall |
|---|---|---|---|---:|---:|---:|---:|---:|
| MCP1700 | `g5-mcp1700-sixparam-live-20261206T065938Z` | `partially_succeeded` | no | 13 | 0 | 26 | 106,200 | 13.837 s |
| SPX3819 | `g5-spx3819-sixparam-live-20261206T070023Z` | `awaiting_review` | yes | 20 | 0 | 27 | 125,824 | 15.734 s |
| TLV702 | `g5-tlv702-sixparam-live-20261206T070135Z` | `awaiting_review` | yes | 13 | 5 | 19 | 62,517 | 10.072 s |

HITL was not auto-approved. SPX3819 stopped on a title-derived `500 mA`
output-current candidate without table-row evidence. TLV702 stopped on six
Table 6 input/output candidates with missing conditions.

### 25.3 Metrics

Strict aggregate:

| Stage | Docs | TP | FP | FN | Micro P | Micro R | Micro F1 | Macro F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| candidate | 3/3 | 12 | 23 | 25 | 0.3429 | 0.3243 | 0.3333 | 0.3333 |
| validated | 3/3 | 0 | 5 | 37 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| committed | 1/3 | 0 | 0 | 10 | — | 0.0000 | — | — |

Content-level diagnostic (in-scope predictions only; conditions ignored;
not official):

| Stage | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| candidate | 35 | 0 | 2 | 1.0000 | 0.9459 | 0.9722 |
| validated | 5 | 0 | 32 | 1.0000 | 0.1351 | 0.2381 |

Key per-document results:

- SPX3819 Dropout candidate: 12/12 strict, F1 1.0. Validated stage is 0/12
  because Validator rejects `EXCLUDED_SOURCE_SECTION`.
- MCP1700 candidate: values, units, identities and evidence are correct, but
  all 10 strict matches fail on `CONDITION_MISMATCH`; common table conditions
  are not inherited.
- TLV702 candidate: 13/15 content matches; all 15 strict matches fail on
  conditions; validated dropout/shutdown (5 records) also fail on missing
  common conditions.

### 25.4 Root causes

- `EXCLUDED_SOURCE_SECTION`: section title is the vendor/part name, so the
  Validator does not recognize the electrical table (MCP1700/SPX3819).
- `UNIT_NOT_IN_EVIDENCE`: unit inheritance from table header/merged unit cells
  is not accepted (MCP1700/SPX3819).
- `CONDITION_NOT_IN_EVIDENCE`: table-header common conditions and footnotes are
  not accepted as condition evidence (MCP1700).
- `CONDITION_MISSING`: Table 6 candidates have no conditions, blocking HITL
  (TLV702).
- `PARAMETER_ROW_MISMATCH` / `ROW_IDENTITY_CONDITION_MISMATCH`: `IGND Ground pin
  current` is not accepted as `quiescent_current` (TLV702).

No human ingestion audit was performed; `error_ingestion_rate` remains
`not_measured`.

Full report: `docs/v2/evaluation/G5_IMPLEMENTATION_REPORT.md`.
