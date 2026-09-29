import pytest
from PIL import Image
from karton_motion.framing.composition import compose
from karton_motion.config import Config,load_config
from karton_motion.captions.layout import groups
from karton_motion.render.timeline import Timeline,Clip,slots


@pytest.mark.parametrize("size",[(1920,1080),(1080,1080),(720,1280)])
def test_fit_preserves_both_edges_and_vertical_does_not_zoom(size):
    image=Image.new("RGB",size,"white")
    for x,color in ((0,"red"),(size[0]-80,"blue")):
        image.paste(color,(x,0,x+80,size[1]))
    result=compose(image,"vertical" if size==(720,1280) else "fit")
    assert result.size==(1080,1920)
    assert result.getpixel((2,960))[0]>200
    assert result.getpixel((1077,960))[2]>200


def test_private_speech_is_removed_from_subtitles():
    config=Config(source="source.mp4")
    timeline=Timeline(total_frames=900,source_sha256="x",clips=[Clip(source_start=10,source_end=40,output_start=0,output_end=900)],slots=slots(config,900))
    transcript={"segments":[{"words":[{"word":"Открываем","start":11,"end":12},
                                    {"word":"секрет","start":12,"end":13},
                                    {"word":"приложение","start":13,"end":14}]}]}
    cues=groups(transcript,timeline,[[12,13]],str(config.font))
    assert [w["text"] for cue in cues for w in cue["words"]]==["Открываем","приложение"]


def test_cyrillic_paths_and_raw_360_rejection(tmp_path):
    folder=tmp_path/"папка с пробелами";folder.mkdir()
    (folder/"видео.insv").write_bytes(b"not a flat export")
    config=folder/"config.yaml";config.write_text("source: видео.insv\n",encoding="utf-8")
    with pytest.raises(ValueError,match="Insta360 Studio"):
        load_config(config)
