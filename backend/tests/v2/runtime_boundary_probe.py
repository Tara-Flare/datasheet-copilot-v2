"""Subprocess probe for real PDF / CLI import-boundary tests."""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.cli.main import main as cli_main  # noqa: E402
from app.parsing.pdf_ingest import PdfIngestService  # noqa: E402


def main() -> None:
    pdf_path = Path(sys.argv[1])
    cache_dir = Path(sys.argv[2])
    state_dir = Path(sys.argv[3])
    script_path = Path(sys.argv[4])
    run_id = sys.argv[5]

    ingestor = PdfIngestService(cache_dir=cache_dir)
    cold = ingestor.ingest(pdf_path)
    hot = ingestor.ingest(pdf_path)

    cli_stdout = io.StringIO()
    with contextlib.redirect_stdout(cli_stdout):
        code = cli_main([
            "run",
            "--pdf", str(pdf_path),
            "--parameter", "dropout_voltage",
            "--fake-client",
            "--fake-client-script", str(script_path),
            "--state-dir", str(state_dir),
            "--cache-dir", str(cache_dir),
            "--run-id", run_id,
            "--max-parallel-workers", "1",
            "--max-model-requests", "4",
            "--max-tool-calls", "6",
            "--json",
        ])
    try:
        cli_payload = json.loads(cli_stdout.getvalue())
    except ValueError:
        cli_payload = {"raw_output": cli_stdout.getvalue()}

    loaded = sorted(
        name for name in sys.modules if name.startswith("app.")
    )
    print(json.dumps({
        "cold": {
            "cache_status": cold.cache_status,
            "cache_hit": cold.cache_hit,
        },
        "hot": {
            "cache_status": hot.cache_status,
            "cache_hit": hot.cache_hit,
        },
        "cli_exit_code": code,
        "cli_output": cli_payload,
        "loaded_modules": loaded,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
