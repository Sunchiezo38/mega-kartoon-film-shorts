"""Private subprocess entry point. No network inference and no public upload."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from pydantic import ValidationError
from ..config import Config
from ..performance import ResourceMonitor
from ..util import atomic_json, log
from ..privacy.text import redact
from .fingerprints import artifacts
from .store import QueueStore, alive


def main(argv=None):
    parser = argparse.ArgumentParser()
    for name in ("database", "job", "lease", "stage", "key", "gate", "response"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--owner", type=int, required=True)
    parser.add_argument("--owner-created", type=float, required=True)
    args = parser.parse_args(argv)
    gate = Path(args.gate)
    deadline = time.monotonic()+30
    while not gate.is_file():
        if time.monotonic() >= deadline or not alive(args.owner, args.owner_created):
            return 3
        time.sleep(.05)
    store = QueueStore(Path(args.database))
    row = store.get(args.job)
    if row["lease"] != args.lease or row["state"] != "running":
        return 3
    config = Config.model_validate(json.loads(row["config_json"]))
    try:
        from .stages import execute
        with ResourceMonitor(stage=args.stage, job_id=args.job) as meter:
            paths = execute(args.stage, config)
        performance = config.work_dir/"local/stage-performance"/(args.stage+".json")
        atomic_json(performance, meter.result)
        records = artifacts(config.work_dir, [*paths, performance])
        store.complete_stage(args.job, args.lease, args.stage, args.key, records, meter.result)
        atomic_json(Path(args.response), {"status": "complete"})
        log(args.stage, "complete", elapsed_sec=meter.result["elapsed_sec"])
        return 0
    except Exception as error:
        if isinstance(error, ValidationError):
            message = "Invalid fields: "+", ".join(".".join(map(str, item["loc"])) for item in error.errors())
        else:
            message = redact(str(error))[:500]
        atomic_json(Path(args.response), {"status": "failed", "error_code": type(error).__name__, "message": message})
        log(args.stage, "failed", error_code=type(error).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
