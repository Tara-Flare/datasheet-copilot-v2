# Datasheet Copilot V2

A CLI-driven Datasheet extraction project built around:

- V2 Domain Skill (`LDO`)
- Tool Calling Agent with real evidence IDs
- Document Graph / Parameter Graph
- Evidence Store and V2 Validator
- Record-level Quality Gate
- SQLite commit and CSV/JSON export
- Run-level model/tool/token/retry/runtime budget
- SQLite Checkpoint and cross-process resume
- Human-in-the-loop review

V1 Pipeline, V1 Graph, DeepSeek JSON extractor, LogicalTableAdapter and old
Validator are intentionally not part of this repository.

## Status

Implemented and verified in this repository:

- V2 CLI `run` / `status` / `resume` / `review`
- Fake Client extraction
- PDF Ingest, cold cache and hot cache
- Document/Parameter Graph, Validator, Gate
- SQLite commit, CSV/JSON export
- HITL review and cross-process recovery
- Global model/tool/token/retry/runtime budget
- V2 + P0 regression suite (360 tests)
- E0–E6 live evaluation and offline replay (`docs/v2/evaluation/LIVE_LLM_EVALUATION.md`)
- G3 TPS7A02 six-parameter development Gold (25 records, frozen SHA256)
- G4 unified extraction specification (`docs/v2/evaluation/EXTRACTION_SPEC.md`)
- Formal logical-row repair for Ground Current in DocumentIndex/EvidenceStore/Tools
- G4 held-out source-only review packages for MCP1700 / SPX3819 / TLV702

G3 development acceptance:

- TPS7A02 six-parameter Gold: 25 records, 126 coverage scopes, frozen at
  `d622e926bd83ff07f630f48dd663c37a3c9906433f4945fb4c8d9f7d8004d1a0`.
- E6 live run: 25/25 Validator-validated, 25/25 committed and exported,
  worker=3, 18 model requests, 65,320 tokens, 0 retries, 10.236 s.
- The repaired `60 nA max` quiescent-current record is extracted from formal
  logical fragment `ev-t9-r9-f0` and committed/exported.
- E5 content coverage is 24/25 (only 60 nA missing); E6 content coverage is
  25/25 under the G3 Gold. Strict E5/E6 F1 is 0.7347/0.76 on G3 Gold.
- G4 candidate corrects six Table 7 common-condition references without
  expanding the TJ row value. Provisional evaluation on that candidate gives
  E6 strict 25/25 and E5 strict 24/25 (only 60 nA missing). The candidate is
  pending human confirmation and is not frozen.

Live validation status:

- Live OpenAI-compatible model calls are validated against the real provider on
  TPS7A02 for E0–E5.
- E5 completed a six-parameter live run with 24/24 Validator-validated,
  24/24 Gate-eligible, 24/24 committed and exported records.
- E5 exercised one bounded live Schema Repair and preserved Dropout
  `IOUT = 200 mA` in SQLite/CSV/JSON.
- Provider generalization beyond TPS7A02 and Gold-level accuracy remain future
  work; E5 success is not a Gold evaluation.

See `docs/v2/evaluation/LIVE_LLM_EVALUATION.md` for E0–E5 metrics, offline
replay results and remaining risks.

Live mode requires explicit `--confirm-live` and credentials from environment
variables. No real API key is included in this repository.

## Requirements

- Python 3.11+
- Docling models for offline PDF parsing
- Optional OpenAI-compatible model endpoint for live extraction

## Install

```bash
uv sync --extra dev
source .venv/bin/activate
```

or:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

## CLI

```bash
PYTHONPATH=backend python -m app.cli --help
```

### Fake Client run

```bash
PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/TPS7A02.pdf \
  --parameter dropout_voltage \
  --fake-client \
  --fake-client-script /path/to/fake-responses.json \
  --state-dir /tmp/v2-state \
  --cache-dir /tmp/v2-cache \
  --run-id demo-run
```

### Status / Resume / Review

```bash
PYTHONPATH=backend python -m app.cli status \
  --run-id demo-run --state-dir /tmp/v2-state --json

PYTHONPATH=backend python -m app.cli resume \
  --run-id demo-run --state-dir /tmp/v2-state --json

PYTHONPATH=backend python -m app.cli review \
  --run-id demo-run --state-dir /tmp/v2-state \
  --submission-file review.json --json
```

### Real model

Real API use is disabled by default. It requires explicit confirmation and
credentials from the environment:

```bash
export LLM_API_KEY=...
export LLM_BASE_URL=...
export LLM_MODEL=...
PYTHONPATH=backend python -m app.cli run \
  --pdf /path/to/file.pdf \
  --confirm-live \
  --model "$LLM_MODEL" \
  --run-id live-run
```

`LLM_API_KEY` is never printed or persisted to the run registry.

## Docling models

Use Docling's normal model cache, or point to an external directory:

```bash
export DOCLING_ARTIFACTS_PATH=/path/to/docling-models
export CUDA_VISIBLE_DEVICES=""
```

Model weights are not committed to this repository.

## Tests

Self-contained tests:

```bash
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

Full V2 + P0 regression with private fixtures:

```bash
PYTHONPATH=backend python -m pytest backend/tests/v2 backend/tests/p0 -q
```

Latest verified result: **360 passed**. Without private fixtures:
**232 passed, 128 skipped**.

Private fixtures are described in `FIXTURE_MANIFEST.json`. They are not
committed. Use `V2_FIXTURE_ROOT` to point tests at an external fixture root.

## Safety

- No real LLM call is made by default.
- Fake Client must be selected explicitly.
- API keys come only from environment variables.
- SQLite, exports, caches and private PDFs are git-ignored.
