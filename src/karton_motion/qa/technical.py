import json
from pathlib import Path
import re
import subprocess
from ..ingest.probe import probe
from ..music.mix import loudness
from ..util import atomic_json,read_json


def check(path: Path):
    metadata=probe(path,timestamps=True)
    video=next(s for s in metadata["streams"] if s["codec_type"]=="video")
    audio=next((s for s in metadata["streams"] if s["codec_type"]=="audio"),{})
    duration=float(metadata["format"]["duration"])
    checks={"dimensions":(video["width"],video["height"])==(1080,1920),
            "h264":video["codec_name"]=="h264","yuv420p":video["pix_fmt"]=="yuv420p",
            "fps30":video["r_frame_rate"]=="30/1" and video["avg_frame_rate"]=="30/1",
            "audio":audio.get("codec_name")=="aac" and audio.get("sample_rate")=="48000",
            "duration":20<=duration<=45,"monotonic_pts":metadata["timestamps"]["monotonic"],
            "av_duration_delta":abs(float(audio.get("duration",0))-float(video["duration"]))<.06}
    decode=subprocess.run(["ffmpeg","-v","info","-i",str(path),"-vf","blackdetect=d=0.12:pix_th=0.04", "-f","null","-"],capture_output=True,encoding="utf-8",errors="replace")
    black=[list(map(float,x)) for x in re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)",decode.stderr)]
    checks["decode"]=decode.returncode==0
    checks["no_black_intervals"]=not black
    audio_metrics=loudness(path)
    checks["true_peak"]=audio_metrics["input_tp"] is None or audio_metrics["input_tp"]<=-1.0
    result={"technical_pass":all(checks.values()),"checks":checks,"black_intervals":black,
            "audio_measured":audio_metrics,"aac_requested_bitrate":192000,"aac_actual_bitrate":audio.get("bit_rate"),
            "duration":duration,"full_visual_playback":False,"publish_ready":False,
            "note":"Technical checks cannot certify semantic quality, privacy or legal compliance."}
    atomic_json(path.parent/"qa_report.json",result)
    return result
