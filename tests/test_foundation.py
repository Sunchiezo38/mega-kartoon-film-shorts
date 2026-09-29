import pytest
from karton_motion.config import Config
from karton_motion.render.timeline import Clip, Timeline, frame, slots
from karton_motion.storage.cache import Cache


def config(**kwargs):
    kwargs["campaign"] = {"enabled": True, **kwargs.get("campaign", {})}
    return Config(source="test.mp4", **kwargs)


def test_campaign_requires_erid_before_publication():
    c = config()
    assert any("erid" in x for x in c.publication_errors())


def test_twenty_second_middle_conflict():
    with pytest.raises(ValueError):
        config(export={"duration": 20})


def test_ad_must_finish_by_twenty():
    with pytest.raises(ValueError):
        config(campaign={"start": 16, "duration": 4.5})


def test_source_mapping_after_cut_and_speed():
    a = Clip(source_start=5, source_end=15, output_start=0, output_end=300)
    b = Clip(source_start=60, source_end=100, output_start=300, output_end=900, speed=2)
    timeline = Timeline(total_frames=900, source_sha256="x", clips=[a,b], slots=slots(config(),900))
    assert b.source_to_frame(80) == 600
    assert [(s.start,s.end) for s in timeline.slots] == [(450,585),(810,900)]
    assert frame("0.05") == 2


def test_cache_corruption_and_scoped_invalidation(tmp_path):
    cache = Cache(tmp_path)
    key = cache.key("asr", "source", {"model": "small", "seed": 38}, "v1")
    cache.put("asr", key, {"words": ["example"]})
    assert cache.get("asr", key)["words"] == ["example"]
    assert cache.key("asr", "different source", {"model":"small", "seed":38}, "v1") != key
    assert cache.get("asr", cache.key("asr", "source", {"model":"small", "seed":38}, "v1"))
    (tmp_path / "asr" / key / "result.json").write_text("{}")
    assert cache.get("asr", key) is None


@pytest.mark.parametrize("placement", ["end", "both"])
def test_end_has_one_owner_of_cta(placement):
    s = slots(config(campaign={"placement":placement}),900)
    assert not any(x.kind == "cta" for x in s)
    assert s[-1].end == 900
