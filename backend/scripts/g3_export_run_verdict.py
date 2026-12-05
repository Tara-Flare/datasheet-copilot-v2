"""Export a completed run verdict from its checkpoint into an E5-style JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.cli.registry import RunRegistry  # noqa: E402
from app.services.run_service import RunService  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir)
    registry = RunRegistry(state_dir / "runs.sqlite")
    record = registry.get(args.run_id)
    if record is None:
        raise SystemExit(f"run not found: {args.run_id}")
    service = RunService.from_pdf(
        record.pdf_path,
        record.to_run_config(),
        client=None,
    )
    try:
        status = service.get_run_status(args.run_id)
    finally:
        service.close()
    if status.verdict is None:
        raise SystemExit("run has no final verdict")
    payload = status.verdict.model_dump(mode="json")
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "run_id": args.run_id,
        "status": status.status,
        "parameters": [
            {
                "parameter_name": verdict.parameter_name,
                "candidates": len(verdict.candidates),
            }
            for verdict in status.verdict.verdicts
        ],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
