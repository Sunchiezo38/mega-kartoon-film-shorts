import concurrent.futures
import json
from pathlib import Path
import pytest
from karton_motion.config import Config
from karton_motion.jobs.store import QueueStore, LeaseLost, STAGES
from karton_motion.jobs.fingerprints import artifacts, checkpoint_valid, stage_key, verify_inputs
from karton_motion.util import digest


def queued(tmp_path):
    store=QueueStore(tmp_path/"queue.sqlite3")
    row=store.add({"source":"fixture.mp4"},{},"request-1")
    return store,row


def test_two_workers_cannot_claim_the_same_or_parallel_heavy_job(tmp_path):
    store,row=queued(tmp_path)
    store.add({"source":"another.mp4"},{},"request-2")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:store.claim(), range(2)))
    assert sum(item is not None for item in results)==1
    assert store.get(row["id"])["state"]=="running"


def test_cancel_preserves_completed_checkpoint_and_revokes_late_stage_write(tmp_path):
    store,row=queued(tmp_path)
    claim=store.claim()
    job,lease=claim["id"],claim["lease"]
    store.begin(job,lease,"analysis","key")
    store.complete_stage(job,lease,"analysis","key",[{"path":"ok"}],{"elapsed_sec":1})
    store.begin(job,lease,"plan","next")
    store.cancel(job)
    with pytest.raises(LeaseLost):
        store.complete_stage(job,lease,"plan","next",[],{})
    store.finish(job,lease,"cancelled")
    store.resume(job)
    assert store.checkpoint(job,"analysis")["state"]=="complete"
    assert store.claim()["lease"]!=lease


def test_dead_worker_recovers_but_stale_lease_cannot_commit(tmp_path):
    store,row=queued(tmp_path)
    claim=store.claim()
    with store.connection(transaction=True) as db:
        db.execute("UPDATE jobs SET owner_created=-1 WHERE id=?",(row["id"],))
    assert store.recover()==[row["id"]]
    assert store.get(row["id"])["state"]=="queued"
    replacement=store.claim()
    with pytest.raises(LeaseLost):
        store.begin(row["id"],claim["lease"],"analysis","key")
    assert replacement["lease"]!=claim["lease"]


def test_result_requires_every_stage_and_processing_does_not_approve_publication(tmp_path):
    store,row=queued(tmp_path)
    claim=store.claim()
    with pytest.raises(ValueError,match="all processing"):
        store.finish(row["id"],claim["lease"],"completed")
    for stage in STAGES:
        store.begin(row["id"],claim["lease"],stage,stage)
        store.complete_stage(row["id"],claim["lease"],stage,stage,[],{})
    store.finish(row["id"],claim["lease"],"completed",result={"index":"results/index.html"})
    assert store.get(row["id"])["publication_state"]=="unreviewed"


def test_changed_source_or_corrupt_checkpoint_is_never_reused(tmp_path):
    path=tmp_path/"result.json"
    path.write_text('{"valid":true}')
    records=artifacts(tmp_path,[path])
    checkpoint={"state":"complete","cache_key":"key","artifacts_json":json.dumps(records)}
    assert checkpoint_valid(tmp_path,checkpoint,"key")
    assert not checkpoint_valid(tmp_path,checkpoint,"other")
    expected={"source":{"path":str(path),"sha256":digest(path)}}
    path.write_text('{"valid":null}')
    assert not checkpoint_valid(tmp_path,checkpoint,"key")
    with pytest.raises(ValueError,match="changed"):
        verify_inputs(expected)
    checkpoint["artifacts_json"]=json.dumps([{"path":"../escape","bytes":1,"sha256":"x"}])
    assert not checkpoint_valid(tmp_path,checkpoint,"key")


def test_crop_or_hook_edits_do_not_invalidate_asr_but_do_invalidate_plan():
    config=Config(source=Path("fixture.mp4"),editing={"mode":"manual","episodes":[
        {"start":0,"end":45,"title":"Test","hooks":["A","B","C"],"reason":"Test"}]})
    changed=config.model_copy(deep=True)
    changed.editing.episodes[0].hooks[0]="Different hook"
    changed.reframe.center=.7
    assert stage_key("analysis",config,{},[])==stage_key("analysis",changed,{},[])
    assert stage_key("plan",config,{},[])!=stage_key("plan",changed,{},[])
    changed.subtitles.offset_seconds=.3
    assert stage_key("analysis",config,{},[])!=stage_key("analysis",changed,{},[])


def test_idempotent_submit_and_explicit_new_request(tmp_path):
    store,row=queued(tmp_path)
    assert store.add({"source":"fixture.mp4"},{},"request-1")["id"]==row["id"]
    assert store.add({"source":"fixture.mp4"},{},"request-1",force=True)["id"]!=row["id"]
