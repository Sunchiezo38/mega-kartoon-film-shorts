from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import uuid
import psutil

STAGES = ("analysis", "plan", "render", "qa", "export")
TERMINAL = ("completed", "failed", "cancelled")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def alive(pid: int | None, created: float | None) -> bool:
    if pid is None or created is None:
        return False
    try:
        return abs(psutil.Process(pid).create_time()-created) < .01
    except psutil.Error:
        return False


class LeaseLost(RuntimeError):
    pass


class QueueStore:
    def __init__(self, database: Path):
        self.database = Path(database).resolve()
        self.root = self.database.parent
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("Unsupported queue database version")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, request_key TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('queued','running','cancel_requested','cancelled','failed','completed')),
                    publication_state TEXT NOT NULL DEFAULT 'unreviewed',
                    config_json TEXT NOT NULL, inputs_json TEXT NOT NULL,
                    created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0, stage TEXT,
                    progress REAL NOT NULL DEFAULT 0,
                    lease TEXT, owner_pid INTEGER, owner_created REAL, heartbeat_utc TEXT,
                    error_code TEXT, error_message TEXT, result_json TEXT
                );
                CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state, created_utc);
                CREATE INDEX IF NOT EXISTS jobs_request ON jobs(request_key);
                CREATE TABLE IF NOT EXISTS checkpoints (
                    job_id TEXT NOT NULL REFERENCES jobs(id), stage TEXT NOT NULL,
                    cache_key TEXT NOT NULL, state TEXT NOT NULL,
                    artifacts_json TEXT NOT NULL DEFAULT '[]', metrics_json TEXT NOT NULL DEFAULT '{}',
                    updated_utc TEXT NOT NULL, PRIMARY KEY(job_id, stage)
                );
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id),
                    at_utc TEXT NOT NULL, stage TEXT, event TEXT NOT NULL, data_json TEXT NOT NULL
                );
                PRAGMA user_version=1;
            """)

    @contextmanager
    def connection(self, *, transaction=False):
        db = sqlite3.connect(self.database, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            if transaction:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if transaction:
                db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db, job_id, event, stage=None, **data):
        db.execute("INSERT INTO events(job_id,at_utc,stage,event,data_json) VALUES(?,?,?,?,?)",
                   (job_id, utc_now(), stage, event, json.dumps(data, ensure_ascii=False)))

    @staticmethod
    def _owned(db, job_id, lease, *, allow_cancel=False):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        states = ("running", "cancel_requested") if allow_cancel else ("running",)
        if not row or row["lease"] != lease or row["state"] not in states:
            raise LeaseLost("Job ownership changed or cancellation was requested")
        return row

    def add(self, snapshot: dict, inputs: dict, request_key: str, *, force=False) -> dict:
        with self.connection(transaction=True) as db:
            if not force:
                previous = db.execute("SELECT * FROM jobs WHERE request_key=? ORDER BY created_utc DESC LIMIT 1",
                                      (request_key,)).fetchone()
                if previous:
                    return dict(previous)
            job_id = uuid.uuid4().hex[:20]
            snapshot = dict(snapshot, work_dir=str(self.root/"work"/job_id))
            now = utc_now()
            db.execute("INSERT INTO jobs(id,request_key,state,config_json,inputs_json,created_utc,updated_utc) VALUES(?,?,'queued',?,?,?,?)",
                       (job_id, request_key, json.dumps(snapshot, ensure_ascii=False),
                        json.dumps(inputs, ensure_ascii=False), now, now))
            self._event(db, job_id, "queued")
        return self.get(job_id)

    def get(self, job_id: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Unknown job ID")
            return dict(row)

    def list(self, limit=100) -> list[dict]:
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT id,state,publication_state,created_utc,updated_utc,attempt,stage,progress,error_code,error_message,result_json FROM jobs ORDER BY created_utc DESC LIMIT ?", (limit,))]

    def claim(self, job_id: str | None = None) -> dict | None:
        with self.connection(transaction=True) as db:
            # One heavy stage per local queue, even when several workers race.
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('running','cancel_requested') LIMIT 1").fetchone():
                return None
            query = "SELECT * FROM jobs WHERE state='queued'"
            row = db.execute(query+(" AND id=?" if job_id else " ORDER BY created_utc LIMIT 1"),
                             (job_id,) if job_id else ()).fetchone()
            if not row:
                return None
            lease = uuid.uuid4().hex
            db.execute("UPDATE jobs SET state='running',attempt=attempt+1,lease=?,owner_pid=?,owner_created=?,heartbeat_utc=?,updated_utc=?,error_code=NULL,error_message=NULL WHERE id=?",
                       (lease, os.getpid(), psutil.Process().create_time(), utc_now(), utc_now(), row["id"]))
            self._event(db, row["id"], "claimed", attempt=row["attempt"]+1)
            claimed_id = row["id"]
        return self.get(claimed_id)

    def heartbeat(self, job_id, lease):
        with self.connection(transaction=True) as db:
            row = self._owned(db, job_id, lease, allow_cancel=True)
            db.execute("UPDATE jobs SET heartbeat_utc=? WHERE id=?", (utc_now(), job_id))
            return row["state"]

    def cancel(self, job_id):
        with self.connection(transaction=True) as db:
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Unknown job ID")
            state = "cancelled" if row["state"] == "queued" else "cancel_requested" if row["state"] == "running" else row["state"]
            db.execute("UPDATE jobs SET state=?,updated_utc=? WHERE id=?", (state, utc_now(), job_id))
            self._event(db, job_id, state)
        return self.get(job_id)

    def progress(self, job_id, lease, stage, fraction):
        if stage not in STAGES or not 0 <= fraction < 1:
            return
        with self.connection(transaction=True) as db:
            row = self._owned(db, job_id, lease, allow_cancel=True)
            if row["stage"] != stage:
                return
            value = (STAGES.index(stage)+fraction)/len(STAGES)
            db.execute("UPDATE jobs SET progress=MAX(progress,?),updated_utc=? WHERE id=?", (value,utc_now(),job_id))

    def resume(self, job_id):
        with self.connection(transaction=True) as db:
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row["state"] not in TERMINAL:
                raise ValueError("Only a stopped or completed job can be resumed")
            db.execute("UPDATE jobs SET state='queued',lease=NULL,owner_pid=NULL,owner_created=NULL,progress=0,stage=NULL,error_code=NULL,error_message=NULL,updated_utc=? WHERE id=?", (utc_now(), job_id))
            self._event(db, job_id, "resumed")
        return self.get(job_id)

    def recover(self) -> list[str]:
        with self.connection() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE state IN ('running','cancel_requested')")]
        recovered = []
        for row in rows:
            if alive(row["owner_pid"], row["owner_created"]):
                continue
            with self.connection(transaction=True) as db:
                state = "cancelled" if row["state"] == "cancel_requested" else "queued"
                changed = db.execute("UPDATE jobs SET state=?,lease=NULL,owner_pid=NULL,owner_created=NULL,stage=NULL,updated_utc=? WHERE id=? AND lease=? AND state=?",
                                     (state, utc_now(), row["id"], row["lease"], row["state"])).rowcount
                if changed:
                    self._event(db, row["id"], "owner_lost", action=state)
                    recovered.append(row["id"])
        return recovered

    def checkpoint(self, job_id, stage):
        with self.connection() as db:
            row = db.execute("SELECT * FROM checkpoints WHERE job_id=? AND stage=?", (job_id, stage)).fetchone()
            return dict(row) if row else None

    def begin(self, job_id, lease, stage, key):
        if stage not in STAGES:
            raise ValueError("Unknown processing stage")
        with self.connection(transaction=True) as db:
            self._owned(db, job_id, lease)
            db.execute("UPDATE jobs SET stage=?,progress=?,updated_utc=? WHERE id=?",
                       (stage, STAGES.index(stage)/len(STAGES), utc_now(), job_id))
            db.execute("INSERT INTO checkpoints(job_id,stage,cache_key,state,updated_utc) VALUES(?,?,?,'running',?) ON CONFLICT(job_id,stage) DO UPDATE SET cache_key=excluded.cache_key,state='running',artifacts_json='[]',metrics_json='{}',updated_utc=excluded.updated_utc", (job_id, stage, key, utc_now()))
            self._event(db, job_id, "started", stage)

    def complete_stage(self, job_id, lease, stage, key, artifacts, metrics):
        with self.connection(transaction=True) as db:
            self._owned(db, job_id, lease)
            changed = db.execute("UPDATE checkpoints SET state='complete',artifacts_json=?,metrics_json=?,updated_utc=? WHERE job_id=? AND stage=? AND cache_key=? AND state='running'",
                                (json.dumps(artifacts), json.dumps(metrics), utc_now(), job_id, stage, key)).rowcount
            if changed != 1:
                raise LeaseLost("Stage checkpoint was superseded")
            self._event(db, job_id, "complete", stage, metrics=metrics)

    def reused(self, job_id, lease, stage):
        with self.connection(transaction=True) as db:
            self._owned(db, job_id, lease)
            db.execute("UPDATE jobs SET stage=?,progress=? WHERE id=?", (stage, (STAGES.index(stage)+1)/len(STAGES), job_id))
            self._event(db, job_id, "checkpoint_reused", stage)

    def finish(self, job_id, lease, state, *, error_code=None, error_message=None, result=None):
        if state not in TERMINAL:
            raise ValueError("Invalid terminal state")
        with self.connection(transaction=True) as db:
            self._owned(db, job_id, lease, allow_cancel=state != "completed")
            if state == "completed":
                completed = {row[0] for row in db.execute("SELECT stage FROM checkpoints WHERE job_id=? AND state='complete'", (job_id,))}
                if not set(STAGES) <= completed:
                    raise ValueError("Cannot finish before all processing checkpoints")
            db.execute("UPDATE jobs SET state=?,progress=CASE WHEN ?='completed' THEN 1 ELSE progress END,lease=NULL,owner_pid=NULL,owner_created=NULL,error_code=?,error_message=?,result_json=?,updated_utc=? WHERE id=?",
                       (state, state, error_code, error_message, json.dumps(result) if result is not None else None, utc_now(), job_id))
            self._event(db, job_id, state, error_code=error_code)

    def events(self, job_id, after=0):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM events WHERE job_id=? AND sequence>? ORDER BY sequence LIMIT 1000", (job_id, after))]
