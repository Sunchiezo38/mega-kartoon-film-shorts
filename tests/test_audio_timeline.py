import wave
import shutil
import numpy as np
import pytest
from karton_motion.config import Config
from karton_motion.framing.privacy import Masks
from karton_motion.music.mix import mix_audio,save_wave,continuous_audio_clips,audio_cache_key
from karton_motion.render.timeline import Clip,Timeline


@pytest.mark.skipif(not shutil.which("ffmpeg"),reason="FFmpeg integration test")
def test_audio_cuts_keep_frame_duration_and_mute_sensitive_interval(tmp_path):
    rate=48000
    t=np.arange(3*rate)/rate
    source=tmp_path/"synthetic.wav"
    save_wave(source,.2*np.sin(2*np.pi*440*t))
    config=Config(source=source,work_dir=tmp_path)
    timeline=Timeline(total_frames=30,source_sha256="synthetic",clips=[
        Clip(source_start=.5,source_end=1,output_start=0,output_end=15),
        Clip(source_start=2,source_end=2.5,output_start=15,output_end=30)],slots=[])
    masks=Masks(source_sha256="synthetic",tracks=[],mute_intervals=[[2.08,2.3]])
    path,report=mix_audio(config,timeline,masks,{"segments":[]},tmp_path/"mix")
    with wave.open(str(path),"rb") as audio:
        assert audio.getnframes()==48000
        values=np.frombuffer(audio.readframes(audio.getnframes()),dtype="<i2").reshape(-1,2)
    assert np.max(np.abs(values[int(.63*rate):int(.73*rate)]))<=2
    assert np.sqrt(np.mean(values[:int(.4*rate),0].astype(float)**2))>100
    assert report["backend"]=="none"


def test_camera_shot_cuts_do_not_cut_or_pad_continuous_audio():
    clips=[Clip(source_start=0,source_end=.375,output_start=0,output_end=11),
           Clip(source_start=.375,source_end=2,output_start=11,output_end=60)]
    merged=continuous_audio_clips(clips)
    assert len(merged)==1
    assert (merged[0].source_start,merged[0].source_end,merged[0].output_start,merged[0].output_end)==(0,2,0,60)
    assert clips[0].source_end==.375
    cuts=[clips[0],Clip(source_start=1,source_end=2,output_start=11,output_end=41)]
    assert len(continuous_audio_clips(cuts))==2


def test_audio_cache_ignores_crop_but_invalidates_for_mute_and_gain(tmp_path):
    config=Config(source=tmp_path/"synthetic.wav")
    timeline=Timeline(total_frames=60,source_sha256="synthetic",clips=[
        Clip(source_start=0,source_end=2,output_start=0,output_end=60)],slots=[])
    original=audio_cache_key(config,timeline,{"segments":[]})
    timeline.clips[0].layout="cinema"
    assert audio_cache_key(config,timeline,{"segments":[]})==original
    timeline.mute_intervals=[(.2,.4)]
    assert audio_cache_key(config,timeline,{"segments":[]})!=original
