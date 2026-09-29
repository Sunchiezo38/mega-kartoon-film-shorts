import pytest
from pydantic import ValidationError
from karton_motion.config import Config
from karton_motion.domain.media import Caption, CropPoint, TextOverlay, Timestamp
from karton_motion.render.timeline import Clip, Slot, Timeline, frame, slots


def base(**changes):
    values = dict(total_frames=1350, source_sha256="test", clips=[Clip(source_start=0, source_end=45, output_start=0, output_end=1350)], slots=[])
    return Timeline(**(values | changes))


def test_no_ads_or_brand_requirements_when_disabled():
    config = Config(source="synthetic.mp4")
    assert not config.campaign.enabled
    assert slots(config, 1350) == []
    assert not any("erid" in message or "оффер" in message for message in config.publication_errors())


@pytest.mark.parametrize("start,end", [(449, 584), (466, 601), (450, 569), (450, 601)])
def test_ad_window_cannot_be_bypassed_by_imported_json(start, end):
    with pytest.raises(ValidationError):
        base(slots=[Slot(kind="ad", start=start, end=end)])


def test_exact_source_pts_preserved_across_cuts_and_speed():
    clip = Clip(source_start=1001/24, source_end=1241/24, source_in=Timestamp(ticks=1001,time_base_den=24),
                source_out=Timestamp(ticks=1241,time_base_den=24),output_start=300,output_end=450,speed=2)
    assert clip.source_in.seconds().numerator == 1001
    assert clip.source_to_frame(1121/24) == 375
    assert frame("0.05") == 2
    with pytest.raises(ValidationError):
        Clip(source_start=0,source_end=10,source_in=Timestamp(ticks=24,time_base_den=24),
             source_out=Timestamp(ticks=240,time_base_den=24),output_start=0,output_end=300)


def test_layers_and_crop_cannot_extend_past_clip_or_output():
    with pytest.raises(ValidationError):
        base(overlays=[TextOverlay(kind="cta",text="Watch",start=1259,end=1350)])
    with pytest.raises(ValidationError):
        base(captions=[Caption(start=1330,end=1351,text="cut")])
    with pytest.raises(ValidationError):
        Clip(source_start=0,source_end=45,output_start=0,output_end=1350,
             crop=[CropPoint(frame=0),CropPoint(frame=1349)])


def test_v1_migration_remains_explicitly_incomplete():
    timeline = Timeline.model_validate({**base().model_dump(),"schema_version":"1"})
    assert timeline.schema_version == "2"
    assert timeline.review_reasons


def test_timeline_roundtrip_keeps_rendered_layers():
    timeline = base(captions=[Caption(start=30,end=80,text="Проверка кириллицы")],
                    overlays=[TextOverlay(kind="cta",text="Финал",start=1260,end=1350)])
    assert Timeline.model_validate_json(timeline.model_dump_json()) == timeline
