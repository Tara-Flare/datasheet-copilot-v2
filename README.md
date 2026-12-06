# Datasheet Copilot V2.0.0

[English](README.md) | [中文](README.zh-CN.md)

Datasheet Copilot V2.0.0 is a CLI-driven LDO datasheet extraction system. It
combines a domain Skill, evidence-backed tool calling, a two-level
Document/Parameter Graph, one unified Validator, a record-level Quality Gate,
SQLite persistence, checkpoint recovery, HITL review and CSV/JSON export.

This repository is the **Datasheet Copilot V2.0.0 release**. The release is
frozen, tagged and published for delivery; the project is positioned as a
personal job-search portfolio project.

## Release snapshot

| Item | Value |
|---|---|
| Version | `2.0.0` (`pyproject.toml`) |
| Release status | Released |
| Git tag | `v2.0.0` (annotated) |
| License | No open-source license declared (portfolio project) |
| Python | 3.11+ (verified on 3.11.17) |
| Parameter scope | Six LDO parameters, one PDF at a time |
| Frozen development Gold | 62 records across 4 documents |
| Gold manifest SHA256 | `db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5` |
| Acceptance run | `g7-accept-sixparam-20261206T125349Z` |
| Validated / Committed | 60 records |
| Auto-completion | 60/71 candidates = 84.5% |
| HITL paused records | 0 |
| Invalid records isolated | 11 |
| Validated Strict Micro F1 | 67.21% |
| Validated Content Micro F1 | 98.36% |
| V2 + P0 tests | 378 collected; 376 passed / 2 skipped |
| No-private-fixture tests | 262 passed / 116 deselected |

The headline F1 values are **Micro F1 at the Validated/Committed stage** under
the frozen G7 development Gold and the G7 evaluator. They are development
regression results, not an independent generalization claim. See
[Evaluation methodology](#evaluation-methodology) for stage and aggregation
definitions.

## What is implemented

- V2 CLI: `run`, `status`, `resume`, `review`.
- PDF ingestion with PyMuPDF text, Docling tables, section/table/footnote
  indexing, logical rows and Evidence IDs.
- LDO Domain Skill for the six-parameter scope.
- Native Tool Calling Agent with real evidence IDs and tool/budget traces.
- Document Graph for planning, dispatch, collection, review, Gate, commit and
  export.
- Parameter Graph for per-parameter extraction, deterministic condition
  assembly, validation, bounded Repair and verdicts.
- One V2 Validator for identity, value type, value, unit, conditions, evidence,
  row state, footnote binding and multi-value binding.
- Record-level Quality Gate; invalid records are isolated and never written.
- SQLite business repository, run registry, budget ledger and LangGraph
  checkpoint.
- Cross-process `status` / `resume` and idempotent review/recovery.
- CSV/JSON export from committed records.
- Stage-wise evaluation with strict/content metrics and coverage guards.
- Offline regression suite plus private real-fixture tests.

No V1 pipeline is part of this repository.

## Architecture

```mermaid
flowchart TB
    CLI[CLI<br/>run / status / resume / review] --> SVC[Run Service]
    SVC --> BUDGET[Budget Manager<br/>model / tool / token / time / retry]
    SVC --> CP[(LangGraph Checkpointer<br/>SQLite)]
    SVC --> DG[Document Graph]

    DG --> INGEST[PDF Ingest<br/>PyMuPDF + Docling]
    INGEST --> IDX[(Document Index<br/>sections / tables / rows)]
    INGEST --> EVID[(Evidence Store<br/>Evidence IDs / footnotes / hashes)]
    DG --> PLAN[Dispatch Six Parameter Tasks]

    PLAN --> PG[Parameter Graph]
    PG --> AGENT[Datasheet Extraction Agent<br/>native tool calling]
    AGENT --> TOOLS[Read-only Tool Registry<br/>search / read table / read footnotes]
    TOOLS --> IDX
    TOOLS --> EVID

    PG --> ASSEMBLE[Deterministic Condition Assembly<br/>table + row + full-temp + footnotes]
    ASSEMBLE --> VAL[Unified V2 Validator]
    VAL --> REPAIR[Bounded Repair]
    REPAIR --> VAL
    REPAIR --> TOOLS
    VAL --> PG

    PG -->|ParameterVerdict| DG
    DG --> GATE[Record-level Quality Gate]
    GATE -->|commit eligible| REPO[(SQLite Business Repository)]
    GATE -->|review required| HITL[HITL Review Batch]
    HITL --> SVC
    REPO --> EXP[CSV / JSON Export]
    DG --> STATUS[Run Status / Verdicts]
    VAL --> OBS[Evaluation / Field Diagnostics]
```

### Execution flow

1. `run` creates a run, initializes budgets and opens the SQLite checkpointer.
2. PDF ingest builds `DocumentIndex` and `EvidenceStore`; tables, sections,
   footnotes, logical rows and content hashes are addressable by Evidence ID.
3. The Document Graph dispatches six independent parameter tasks.
4. Each Parameter Graph task calls the Agent, which may use read-only tools.
5. Candidate conditions are assembled deterministically from the cited row,
   table/section defaults, full-temperature markers and applicable footnotes.
6. The unified Validator checks evidence, identity, value, unit, conditions,
   footnote binding, row state and multi-value binding.
7. Bounded Repair may re-read evidence or reassemble conditions; it cannot
   bypass the Validator.
8. The Document Graph applies the record-level Quality Gate. Valid records are
   committed; pending records become HITL; invalid records are isolated.
9. Committed records are exported to JSON/CSV and surfaced by `status`.

### Responsibility boundaries

- The Agent proposes candidates; it does not write databases or approve records.
- Parameter Graph never writes business data and never calls the Gate directly.
- The Quality Gate is the only path to formal commit.
- HITL review does not bypass revalidation or the Gate.
- Checkpoints are workflow recovery state, not the business database.
- Evaluation is read-only and never routes production records.

## Repository layout

```text
datasheet-copilot-v2/
├── backend/
│   ├── app/
│   │   ├── agents/          Document Graph, Parameter Graph, Agent, Repair
│   │   ├── budget/          Model/tool/token/time/retry budgets
│   │   ├── checkpoint/      LangGraph SQLite serializer helpers
│   │   ├── cli/             run/status/resume/review commands
│   │   ├── evaluation/      Gold, coverage, matcher, metrics, reports
│   │   ├── export/          CSV/JSON export service
│   │   ├── parsers/         PDF/table parsing primitives
│   │   ├── parsing/         DocumentIndex, EvidenceStore, logical rows
│   │   ├── repository/      Business SQLite repository and commit service
│   │   ├── schemas/         Pydantic contracts and workflow state
│   │   ├── services/        Run service orchestration
│   │   ├── skills/          LDO Skill (six-parameter manifest and prompts)
│   │   ├── tools/           Read-only datasheet tools and registry
│   │   └── validation/      Unified Validator, rules, units, Quality Gate
│   ├── scripts/             P0/G3–G7 evaluation and Gold build scripts
│   └── tests/
│       ├── v2/              V2 unit/integration/regression tests
│       └── p0/              P0 checkpoint/tool/HITL/state tests
├── docs/
│   ├── DATA_LAYOUT.md
│   └── v2/
│       ├── PRD.md, SCOPE.md, ARCHITECTURE.md, ROADMAP.md
│       ├── p0/              P0 technical-validation reports
│       └── evaluation/      G1–G8 reports, Gold summaries, release report
├── data/                    Private fixtures/PDF/cache (git-ignored)
├── docling-models/          External model weights (git-ignored)
├── docling-models.sha256    Model provenance manifest
├── FIXTURE_MANIFEST.json    Private fixture hashes
├── MIGRATION_MANIFEST.json  V1→V2 migration record
├── pyproject.toml           Package metadata and pinned dependencies
├── uv.lock                  Reproducible dependency lock
├── README.md
└── README.zh-CN.md
```

## Requirements

- Python 3.11+
- `uv` (recommended) or a standard `venv` + pip
- Docling model artifacts for PDF parsing
- An OpenAI-compatible model endpoint only for live extraction

The pinned runtime dependencies are declared in `pyproject.toml` and locked in
`uv.lock` (Docling 2.151.1, LangGraph 1.2.24, OpenAI 3.57.0, Pydantic 2.14.4,
PyMuPDF 2.1, pandas 3.1.1, python-dotenv 1.2.4).

## Installation

Recommended:

```bash
uv sync --extra dev
source .venv/bin/activate
```

Alternative:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

Docling model weights are external and are not committed:

```bash
export DOCLING_ARTIFACTS_PATH=/path/to/docling-models
export CUDA_VISIBLE_DEVICES=""
```

`docling-models.sha256` records the expected model-file hashes. A normal
Docling cache can be used instead of an explicit directory.

## Configuration

Copy `.env.example` to `.env` for local use. `.env` is git-ignored.

| Variable | Required | Purpose |
|---|---|---|
| `LLM_API_KEY` | Live only | OpenAI-compatible API key |
| `LLM_BASE_URL` | Live only | OpenAI-compatible endpoint |
| `LLM_MODEL` | Live only | Model identifier |
| `DOCLING_ARTIFACTS_PATH` | Optional | External Docling model directory |
| `CUDA_VISIBLE_DEVICES` | Optional | Set empty for CPU-only parsing |
| `V2_FIXTURE_ROOT` | Optional | External private fixture root |
| `V2_DOCLING_CACHE_PATH` | Optional | Explicit Docling cache file |

Real model calls require both credentials and `--confirm-live`. API keys are
never printed by the CLI and are not written to the run registry.

## Quick start: offline Fake Client

```bash
PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/TPS7A02.pdf \
  --parameter dropout_voltage \
  --fake-client \
  --fake-client-script /path/to/fake-responses.json \
  --state-dir /tmp/v2-state \
  --cache-dir /tmp/v2-cache \
  --run-id demo-run \
  --json
```

The Fake Client script is a JSON list of model responses containing tool calls
and a final Candidate payload. Fake mode never calls a real provider.

## Six-parameter extraction

The frozen V2.0.0 scope contains exactly six parameters:

| Parameter | Meaning | Typical source | Main boundary |
|---|---|---|---|
| `input_voltage` | Operating input range | Recommended Operating Conditions / Electrical Characteristics | Excludes Absolute Maximum and UVLO thresholds |
| `output_voltage` | Regulated output voltage | Electrical Characteristics / Recommended Operating Conditions | Excludes output-voltage accuracy |
| `output_current` | Rated/maximum continuous output current | Electrical Characteristics / Recommended Operating Conditions | Excludes current limit, foldback and short-circuit current |
| `quiescent_current` | No-load, enabled ground current | Electrical Characteristics | Excludes loaded/dropout ground current |
| `dropout_voltage` | Input-to-output differential at regulation loss | Electrical Characteristics | Measurement definition is not a test condition |
| `shutdown_current` | Disabled-state supply/ground current | Electrical Characteristics | Requires explicit disabled-state evidence |

### Live extraction command

```bash
export LLM_API_KEY=...
export LLM_BASE_URL=...
export LLM_MODEL=...

PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/device.pdf \
  --parameters input_voltage,output_voltage,output_current,quiescent_current,dropout_voltage,shutdown_current \
  --confirm-live \
  --model "$LLM_MODEL" \
  --state-dir /tmp/v2-live-state \
  --cache-dir /tmp/v2-docling-cache \
  --export-dir /tmp/v2-live-state/exports \
  --export-format json --export-format csv \
  --run-id live-sixparam \
  --json
```

### Accepted example (TLV702, G7 acceptance run)

| Parameter | Accepted values | Representative condition source |
|---|---|---|
| `input_voltage` | 2 min, 5.5 max | Recommended Operating Conditions public condition |
| `output_voltage` | 1.2 min, 4.8 max | Recommended Operating Conditions public condition |
| `output_current` | 0 min, 300 max | Recommended Operating Conditions public condition |
| `quiescent_current` | 35 typ, 55 max | Electrical Characteristics table + row |
| `dropout_voltage` | 260 typ, 375 max | Row + VEN/COUT/TJ + Note 1 |
| `shutdown_current` | 400 typ, 1 typ, 2 max | Disabled-state rows + table/footnote conditions |

An exported record is evidence-addressable, not a bare value:

```json
{
  "record_id": "rec_...",
  "document_id": "doc_99b2370e84344870",
  "part_number": "TLV702",
  "parameter_name": "dropout_voltage",
  "raw_value": "375",
  "value_type": "max",
  "original_unit": "mV",
  "normalized_unit": "mv",
  "test_conditions": "VIN = 0.98 × VOUT(nom); IOUT = 300 mA; VEN = 0.9 V; COUT = 1 μF; TJ = –40°C to +125°C; VDO is measured for devices with VOUT(nom) ≥2.35 V",
  "variant_scope": "*",
  "evidence": [
    {"evidence_id": "ev-t8-r4", "kind": "table_row", "table_id": 8, "row_index": 4},
    {"evidence_id": "ev-fn-fn-p5-1", "kind": "footnote", "table_ids": [8]}
  ]
}
```

## Real business-loop demonstration

The final G7 acceptance run exercised the complete loop on four development
documents:

```bash
# 1. Run and persist candidates/verdicts
PYTHONPATH=backend python -m app.cli run ...

# 2. Inspect run status and review batch
PYTHONPATH=backend python -m app.cli status --run-id ... --state-dir ... --json

# 3. Resume a paused run (if any)
PYTHONPATH=backend python -m app.cli resume --run-id ... --state-dir ... --json

# 4. Submit a human review action (if required)
PYTHONPATH=backend python -m app.cli review --run-id ... --state-dir ... \
  --submission-file review.json --json

# 5. Read committed JSON/CSV exports
ls /tmp/v2-live-state/exports
```

Example `status --json` result from the TLV702 acceptance run:

```json
{
  "status": "succeeded",
  "review_state": "none",
  "review_required": false,
  "review_batch": [],
  "commit": {
    "status": "committed",
    "committed_count": 13
  },
  "export": {
    "status": "exported",
    "record_count": 13
  }
}
```

Final acceptance outcome:

| Document | Status | HITL | Candidates | Validated | Invalid | Committed/Exported |
|---|---|---:|---:|---:|---:|---:|
| TPS7A02 | `succeeded` | 0 | 25 | 25 | 0 | 25 |
| MCP1700 | `partially_succeeded` | 0 | 13 | 10 | 3 | 10 |
| SPX3819 | `partially_succeeded` | 0 | 20 | 12 | 8 | 12 |
| TLV702 | `succeeded` | 0 | 13 | 13 | 0 | 13 |
| **Total** |  | **0** | **71** | **60** | **11** | **60** |

Invalid records were isolated and did not block the rest of the document. No
record was auto-approved. There were no paused HITL tasks in this acceptance
run, so the human decision list is empty.

## Evaluation methodology

### Gold and evaluator

- Gold: frozen G7 development Gold, 62 records, four documents.
- Gold schema: `ldo-gold/v1`; adapter: `eval-adapter/ldo-v1`.
- Evaluator: `backend/scripts/g7_evaluate_runs.py`, using
  `app/evaluation` matching, normalization, coverage and metrics.
- Evaluator version anchor: the evaluator has no separate semantic version;
  the release commit SHA + evaluator script path + schema/adapter versions are
  the version anchor. G8 does not change the evaluator.
- Gold manifest SHA256:
  `db49241e6aea77daaac20004ff765c45dcaa65729729eb4039f3d89afcaab6d5`.
- Development split only. This is a regression set, not an independent
  hold-out for the current code.

### Stages

- **Candidate**: all candidates returned by the Agent before Validator/Gate.
- **Validated**: candidates whose Validator status is `validated`.
- **Committed**: records that passed the Quality Gate, were written to SQLite
  and exported.

### Strict vs Content

- **Strict** requires document/identity, evaluation group, value type, value,
  complete condition set and primary evidence match.
- **Content** requires document/identity, value type, value and unit. It does
  **not** require conditions or evidence, so it measures value correctness
  rather than source-condition fidelity.
- Both use maximum bipartite matching, so duplicates and extra predictions are
  counted as FP/FN rather than silently ignored.

### Micro vs Macro

- **Micro**: pool TP/FP/FN across all four documents and all parameters, then
  compute precision, recall and F1.
- **Macro**: compute F1 per parameter from its TP/FP/FN, then take the
  unweighted mean across parameters. It is not a per-document average.
- `Strict F1 67.21%` and `Content F1 98.36%` below are **Validated/Committed
  Micro** results.

### Before / After

| Row | Meaning |
|---|---|
| Before | Historical predictions re-evaluated on the frozen G7 Gold and G7 evaluator (candidate stage). Not a current run. |
| After (Candidate) | Current real run, Candidate stage. |
| After (Validated) | Current real run, Validated stage. |
| After (Committed) | Current real run, Committed/exported stage. |

| Metric | Before (historical candidate) | After Candidate | After Validated | After Committed |
|---|---:|---:|---:|---:|
| Strict Micro F1 | 0.3846 | 0.6260 | **0.6721** | **0.6721** |
| Content Micro F1 | 0.9023 | 0.9160 | **0.9836** | **0.9836** |
| Strict Macro F1 | — | 0.8611 | 0.8611 | 0.8611 |
| HITL records | 40 | — | **0** | **0** |
| Committed documents | 0/4 | — | — | **4/4** |

### Per-document results (Validated)

| Document | Strict F1 | Content F1 | Strict TP/FP/FN | Notes |
|---|---:|---:|---:|---|
| TPS7A02 | 0.2400 | 1.0000 | 6/19/19 | Strict condition-set difference; values/units/evidence correct |
| MCP1700 | 1.0000 | 1.0000 | 10/0/0 | Complete strict match |
| SPX3819 | 1.0000 | 1.0000 | 12/0/0 | Complete strict match |
| TLV702 | 0.9286 | 0.9286 | 13/0/2 | Two Electrical Characteristics input-voltage records missing |
| **Micro** | **0.6721** | **0.9836** | **41/19/21** |  |

### Cost and runtime (hot PDF cache)

| Document | Model requests | Tool calls | Tokens | End-to-end elapsed |
|---|---:|---:|---:|---:|
| TPS7A02 | 21 | 21 | 92,696 | 14.029 s |
| MCP1700 | 20 | 21 | 87,780 | 11.159 s |
| SPX3819 | 27 | 35 | 141,644 | 13.762 s |
| TLV702 | 21 | 20 | 81,679 | 11.279 s |
| **Total** | **89** | **97** | **403,799** | **50.229 s** |

`pdf_ingest.cache_status = hit` and `parse_elapsed_ms = 0` for all four
documents. These timings are hot-cache development timings, not cold-parse or
production latency guarantees.

## Known limitations

- **TPS7A02 strict condition difference**: the assembly includes the 6.5
  section `Specified at ...` table-level conditions, while the frozen Gold
  records only row conditions for those rows. Values, units, types, identity
  and evidence are correct; Content F1 is 1.0. Gold was not modified.
- **TLV702 two missing records**: the second pair of Electrical
  Characteristics input-voltage rows (`2 V / 5.5 V`) is not recalled; the
  Recommended Operating Conditions pair is present.
- **SPX3819 budget exhaustion**: one output-voltage task exhausted its tool
  budget; this is reported as a failure, not converted into a pass.
- **Non-numeric and state-invalid candidates**: MCP1700 percentage-accuracy
  values and SPX3819 disabled/enabled state mismatches are isolated as invalid,
  not counted as validated or committed.
- **Evaluation scope**: the four documents are the G7 development set. G7/G8
  changes were developed against this set; the results must not be presented as
  independent generalization accuracy. Earlier G5 hold-out results remain the
  generalization diagnosis and had different, lower metrics.
- **No production audit**: `error_ingestion_rate` is `not_measured` without an
  independent human audit of committed records.
- **License**: this repository does not currently include a `LICENSE` file.
  Publication terms must be confirmed before public distribution.

## Tests

```bash
# Full V2 + P0 suite (requires private fixtures for the requires_data tests)
PYTHONPATH=backend python -m pytest -q

# Self-contained suite without private fixtures
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

Verified collection and results:

| Scope | Collected | Result |
|---|---:|---|
| V2 | 331 | 329 passed / 2 skipped |
| P0 | 47 | 47 passed |
| **V2 + P0** | **378** | **376 passed / 2 skipped** |
| No private fixtures | 262 selected / 378 | 262 passed / 116 deselected |

The historical G7 acceptance summary recorded `377` V2+P0 tests before the final legal-zero
regression test was added. The current collection is `378`: V2 is 331 (was
330), P0 remains 47.

Private fixtures are described in `FIXTURE_MANIFEST.json` and are not
committed. Use `V2_FIXTURE_ROOT` to point tests at an external fixture root.

## Security and data policy

- `.env` is git-ignored; only `.env.example` is committed.
- No API key, bearer token or provider credential is committed.
- Private PDFs, Docling caches, SQLite databases, exports and model weights are
  git-ignored.
- `.env.example` contains empty placeholders.
- Historical evaluation reports contain local acceptance paths that are
  environment-specific; they are not runtime requirements.
- No live model call occurs without `--confirm-live` and explicit credentials.

## Artifacts and documentation

Key documents:

- `docs/v2/evaluation/G8_RELEASE_REPORT.md` — final release report.
- `docs/v2/evaluation/G8_TEST_RESULTS.md` — final V2/P0 and no-private test results.
- `docs/v2/evaluation/G7_IMPLEMENTATION_REPORT.md` — G7 business-loop fixes and
  final four-document regression.
- `docs/v2/evaluation/G7_BUSINESS_LOOP_ACCEPTANCE.json` — machine-readable
  acceptance result.
- `docs/v2/evaluation/LIVE_LLM_EVALUATION.md` — E0–E6 live evaluation history.
- `docs/v2/ARCHITECTURE.md` — design-time architecture contract.
- `docs/DATA_LAYOUT.md` — fixture and data policy.
- `FIXTURE_MANIFEST.json` — private fixture hashes.

External acceptance artifacts (not committed):

```text
/data/data1/sys/jupyter-lab/v2-live-runs/g7-accept-sixparam-20261206T125349Z/
/data/data1/sys/jupyter-lab/v2-eval-runs/g5-20261206T054643Z/g7_business_loop_acceptance.zip
```

Release status: **released as `v2.0.0`; no open-source license is declared.**
