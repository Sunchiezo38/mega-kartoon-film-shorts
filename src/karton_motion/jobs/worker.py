from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import psutil
from ..config import Config
from ..util import atomic_json, read_json, log
from ..privacy.text import redact
from .fingerprints import checkpoint_valid, inputs_for, request_key, stage_key, verify_inputs
from .process import ProcessGroup
from .store import QueueStore, STAGES, LeaseLost


def submit(config: Config, *, force=False) -> tuple[QueueStore, dict]:
    store = QueueStore(config.jobs.directory/"queue.sqlite3")
    inputs = inputs_for(config)
    frozen = config.model_dump(mode="json")
    frozen["cache_dir"] = str(config.cache_root.resolve())
    if config.editing.mode=="automatic":
        from ..analysis.semantic_model import model_manifest
        frozen["models"]["ollama_models_dir"]=str(model_manifest(config).parents[4])
    row = store.add(frozen, inputs, request_key(config, inputs), force=force)
    workspace = Path(json.loads(row["config_json"])["work_dir"])
    workspace.mkdir(parents=True, exist_ok=True)
    # Local-only snapshot; never part of the shareable export bundle.
    atomic_json(workspace/"snapshot.json", json.loads(row["config_json"]))
    return store, row


def run_stage(store, row, stage, key, config):
    job_id, lease = row["id"], row["lease"]
    token = uuid.uuid4().hex
    gate = config.work_dir/"control"/(token+".gate")
    response = config.work_dir/"control"/(token+".json")
    gate.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "karton_motion.jobs.stage", "--database", str(store.database),
               "--job", job_id, "--lease", lease, "--stage", stage, "--key", key,
               "--gate", str(gate), "--response", str(response), "--owner", str(os.getpid()),
               "--owner-created", str(psutil.Process().create_time())]
    environment = dict(os.environ, KARTON_JOB_ID=job_id, PYTHONUTF8="1")
    logpath = config.work_dir/"processing.jsonl"
    group = None
    process = None
    last_progress = None
    (config.work_dir/"progress.json").unlink(missing_ok=True)
    try:
        with logpath.open("ab") as output:
            process = subprocess.Popen(command, stdout=output, stderr=output, env=environment,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            group = ProcessGroup(process, config.resources.ram_limit_gb)
            atomic_json(gate, {"lease": lease})
            while process.poll() is None:
                if store.heartbeat(job_id, lease) == "cancel_requested":
                    raise InterruptedError("Cancellation requested")
                progress_path=config.work_dir/"progress.json"
                if progress_path.is_file():
                    progress=read_json(progress_path)
                    if progress.get("job_id")==job_id and progress.get("stage")==stage and progress!=last_progress:
                        store.progress(job_id,lease,stage,float(progress.get("fraction",0)))
                        last_progress=progress
                time.sleep(.25)
            if store.get(job_id)["state"] == "cancel_requested":
                raise InterruptedError("Cancellation requested")
            result = read_json(response) if response.is_file() else {}
            if process.returncode != 0 or result.get("status") != "complete":
                code = result.get("error_code", "NativeWorkerExit")
                message = result.get("message", "Worker exited without a checkpoint; completed earlier stages are retained")
                raise StageFailure(code, message)
    finally:
        if group is not None:
            group.close()
        elif process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        gate.unlink(missing_ok=True)


class StageFailure(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def run_once(store: QueueStore, job_id=None):
    store.recover()
    row = store.claim(job_id)
    if row is None:
        return None
    job_id, lease = row["id"], row["lease"]
    config = Config.model_validate(json.loads(row["config_json"]))
    config.work_dir.mkdir(parents=True, exist_ok=True)
    inputs = json.loads(row["inputs_json"])
    previous = []
    try:
        verify_inputs(inputs)
        for stage in STAGES:
            if store.heartbeat(job_id, lease) == "cancel_requested":
                raise InterruptedError("Cancellation requested")
            key = stage_key(stage, config, inputs, previous)
            checkpoint = store.checkpoint(job_id, stage)
            if checkpoint_valid(config.work_dir, checkpoint, key):
                store.reused(job_id, lease, stage)
                log(stage, "checkpoint_reused", job_id=job_id)
            else:
                store.begin(job_id, lease, stage, key)
                log(stage, "started", job_id=job_id)
                run_stage(store, row, stage, key, config)
                verify_inputs(inputs)
            checkpoint = store.checkpoint(job_id, stage)
            if not checkpoint_valid(config.work_dir, checkpoint, key):
                raise StageFailure("InvalidCheckpoint", "Stage artifacts did not match their recorded hashes")
            previous = [{"stage": stage, "key": key, "artifacts": json.loads(checkpoint["artifacts_json"])}]
        store.finish(job_id, lease, "completed", result=read_json(config.work_dir/"result.json"))
    except (InterruptedError, KeyboardInterrupt):
        store.finish(job_id, lease, "cancelled", error_code="Cancelled", error_message="Stopped; completed checkpoints retained")
    except LeaseLost:
        # Another owner may already have recovered this row; never overwrite it.
        pass
    except Exception as error:
        store.finish(job_id, lease, "failed", error_code=getattr(error, "code", type(error).__name__),
                     error_message=redact(str(error))[:500])
    return store.get(job_id)


def run_worker(store: QueueStore, *, watch=False):
    processed = []
    while True:
        row = run_once(store)
        if row is None:
            if not watch:
                return processed
            time.sleep(.5)
        else:
            processed.append({"id": row["id"], "state": row["state"]})
            log("job", row["state"], job_id=row["id"], error_code=row["error_code"])
