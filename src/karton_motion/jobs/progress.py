from __future__ import annotations

import os
from pathlib import Path
from ..util import atomic_json


def report(root: Path, stage: str, fraction: float, **detail):
    atomic_json(root/"progress.json", {"job_id": os.environ.get("KARTON_JOB_ID", "interactive"),
                 "stage": stage, "fraction": max(0, min(.999, fraction)), **detail})
