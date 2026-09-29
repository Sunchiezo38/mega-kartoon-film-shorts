import pytest
from karton_motion.domain.media import Caption,HookVariant,TextOverlay
from karton_motion.editorial.revision import Edits,edited_timeline,save_revision
from karton_motion.render.timeline import Timeline,Clip
from karton_motion.util import atomic_json,digest


def timeline():
    return Timeline(total_frames=240,source_sha256="synthetic",clips=[Clip(source_start=10,source_end=18,output_start=0,output_end=240)],
                    slots=[],hooks=[HookVariant(text=text,reason="synthetic",source_start=10,source_end=18) for text in ("First fact","Second fact","Third fact")],
                    overlays=[TextOverlay(kind="hook",text="First fact",start=0,end=90)])


def test_revision_changes_hook_and_crop_without_mutating_original():
    original=timeline()
    result=edited_timeline(original,Edits(base_timeline_sha256="x",selected_hook=2,crops=[{"clip":0,"layout":"crop","center_x":.3,"width":.4}]))
    assert original.selected_hook==0 and original.clips[0].layout=="fit"
    assert result.overlays[0].text=="Third fact"
    assert result.clips[0].crop[-1].frame==240
    assert result.clips[0].crop[0].center_x==.3


def test_sensitive_caption_revision_adds_source_audio_mute_before_redaction():
    result=edited_timeline(timeline(),Edits(base_timeline_sha256="x",captions=[Caption(start=30,end=90,text="Email: alice@example.test")]))
    assert "alice" not in result.captions[0].text
    assert result.mute_intervals==[(10.88,13.12)]


def test_stale_revision_and_overlapping_captions_are_rejected(tmp_path):
    path=tmp_path/"timeline.json";atomic_json(path,timeline().model_dump(mode="json"))
    with pytest.raises(ValueError,match="changed"):
        save_revision(path,Edits(base_timeline_sha256="wrong"),tmp_path/"new.json")
    with pytest.raises(ValueError,match="Overlapping"):
        edited_timeline(timeline(),Edits(base_timeline_sha256=digest(path),captions=[Caption(start=30,end=90,text="First"),Caption(start=80,end=120,text="Second")]))
