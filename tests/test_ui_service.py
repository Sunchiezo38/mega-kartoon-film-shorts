from pathlib import Path

import pytest

from karton_motion.config import Config
from karton_motion.ui.service import Studio
from karton_motion.util import atomic_json


def test_empty_workspace_opens_in_studio_but_cannot_run_a_missing_source(tmp_path):
    import yaml
    from karton_motion.config import load_config
    path=tmp_path/"config.yaml"
    path.write_text(yaml.safe_dump({"source":"data/input.mp4"}),encoding="utf-8")
    studio=Studio(path)
    assert studio.state()["sources"]==[]
    with pytest.raises(ValueError,match="Исходное видео"):
        load_config(path)


def test_manual_ui_import_resets_rights_and_accepts_a_different_duration(tmp_path, monkeypatch):
    studio=Studio.__new__(Studio)
    studio.config=Config(source=tmp_path/"old.mp4")
    studio.config.rights.verified=True
    studio.config.rights.publishing_allowed=True
    studio.config.subtitles.file=tmp_path/"old.srt"
    studio.config.masks_file=tmp_path/"old-masks.json"
    studio.source=lambda _: {"path":str(tmp_path/"new.mp4"),"name":"New source","sha256":"synthetic","duration":120,"template":None}
    captured=[]
    def submit(config, **_):
        captured.append(config)
        return None,{"id":"fixture","state":"queued"}
    monkeypatch.setattr("karton_motion.ui.service.submit",submit)
    studio.create_job({"source_id":"fixture","mode":"manual","start":10,"end":70,
                       "hooks":["First fact","Second fact","Third fact"]})
    config=captured[0]
    assert config.export.min_duration==config.export.max_duration==config.export.duration==60
    assert config.subtitles.file is None and config.masks_file is None
    assert not config.rights.verified and not config.rights.publishing_allowed
    with pytest.raises(ValueError,match="три"):
        studio.create_job({"source_id":"fixture","mode":"manual","start":0,"end":8,"hooks":[]})


def test_local_review_is_bound_to_video_metadata_campaign_and_account_scope(tmp_path):
    studio=Studio.__new__(Studio)
    studio.directory=tmp_path/"ui"
    folder=tmp_path/"fixture";folder.mkdir()
    (folder/"video.mp4").write_bytes(b"synthetic test artifact, not a real reviewed video")
    for filename in ("timeline.json","hooks.json"):
        atomic_json(folder/filename,{"test_fixture":True})
    atomic_json(folder/"qa_report.json",{"technical_pass":True})
    config=Config(source=tmp_path/"fixture.mp4")
    studio.result_folder=lambda *_:(folder,config)
    version=studio.version(folder,config)
    with pytest.raises(ValueError,match="звук"):
        studio.confirm_review("fixture",1,{"version":version,"checks":{"playback":True}})
    result=studio.confirm_review("fixture",1,{"version":version,"checks":{"playback":True,"audio":True,"privacy":True}})
    assert result["confirmed"] and not result["publish_ready"]
    atomic_json(folder/"hooks.json",{"test_fixture":True,"title":"changed metadata"})
    assert not studio.review_status(folder,config)["confirmed"]
    with pytest.raises(ValueError,match="Версия"):
        studio.confirm_review("fixture",1,{"version":version,"checks":{"playback":True,"audio":True,"privacy":True}})
    metadata_version=studio.version(folder,config)
    config.campaign.brand="Revised brand"
    assert studio.version(folder,config)!=metadata_version
