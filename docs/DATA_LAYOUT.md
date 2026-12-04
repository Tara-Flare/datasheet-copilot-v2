# V2 Fixture Layout and Test Data Policy

This repository separates committed code from private test fixtures.

## Public / self-contained

Committed:

- Source code
- Tests that use synthetic data and `tmp_path`
- V2 design docs
- Dependency lock files
- `FIXTURE_MANIFEST.json` and `MIGRATION_MANIFEST.json`

Run without private fixtures:

```bash
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

Tests marked `requires_data` are skipped when private fixtures are absent.

## Private fixtures

Not committed:

```text
data/
├── samples/TPS7A02.pdf
├── outputs/TPS7A02.raw_structure.v1.json
├── cache/docling/<exact-docling-cache>.json
└── fixtures/tps7a02-e2e-compact.json
```

The exact expected hashes and paths are in `FIXTURE_MANIFEST.json`.

Use an external fixture root:

```bash
export V2_FIXTURE_ROOT=/path/to/private-fixtures
export V2_DOCLING_CACHE_PATH=/path/to/private-fixtures/data/cache/docling/<file>.json
PYTHONPATH=backend python -m pytest backend/tests/v2 backend/tests/p0 -q
```

`V2_FIXTURE_ROOT` must contain the same relative paths (`data/samples/...`,
`data/outputs/...`, `data/cache/...`, `data/fixtures/...`).

## Docling models

Model weights are external and not committed:

```bash
export DOCLING_ARTIFACTS_PATH=/path/to/docling-models
export CUDA_VISIBLE_DEVICES=""
```

`docling-models.sha256` is the provenance manifest for the model directory.

## Runtime data

These are generated locally and must not be committed:

- `.env`
- `*.sqlite` checkpoints, business databases and budget ledgers
- `exports/`
- `data/cache/`
- `data/outputs*/`
