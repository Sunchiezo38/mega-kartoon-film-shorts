import json
from pathlib import Path
import re
import subprocess
import struct
from ..ingest.probe import probe
from ..music.mix import loudness
from ..util import atomic_json,read_json


def fast_start(path):
    atoms=[]
    size=path.stat().st_size
    with path.open("rb") as stream:
        while stream.tell()+8<=size:
            start=stream.tell()
            length,kind=struct.unpack(">I4s",stream.read(8))
            header=8
            if length==1:
                extended=stream.read(8)
                if len(extended)!=8:return False
                length=struct.unpack(">Q",extended)[0];header=16
            if length==0:length=size-start
            if length<header or start+length>size:return False
            atoms.append(kind)
            stream.seek(start+length)
    return b"moov" in atoms and b"mdat" in atoms and atoms.index(b"moov")<atoms.index(b"mdat")


def check(path: Path):
    metadata=probe(path,timestamps=True)
    video=next(s for s in metadata["streams"] if s["codec_type"]=="video")
    audio=next((s for s in metadata["streams"] if s["codec_type"]=="audio"),{})
    duration=float(metadata["format"]["duration"])
    timeline=None
    if (path.parent/"timeline.json").is_file():
        from ..render.timeline import Timeline
        timeline=Timeline.model_validate(read_json(path.parent/"timeline.json"))
    checks={"dimensions":(video["width"],video["height"])==(1080,1920),
            "h264":video["codec_name"]=="h264","yuv420p":video["pix_fmt"]=="yuv420p",
            "fps30":video["r_frame_rate"]=="30/1" and video["avg_frame_rate"]=="30/1",
            "audio":audio.get("codec_name")=="aac" and audio.get("sample_rate")=="48000",
            "duration":abs(float(video["duration"])-timeline.total_frames/30)<.034 if timeline else 3<=duration<=180,
            "monotonic_pts":metadata["timestamps"]["monotonic"],"fast_start":fast_start(path),
            "av_duration_delta":abs(float(audio.get("duration",0))-float(video["duration"]))<.06}
    if timeline:
        checks["frame_count"]=int(video.get("nb_frames",0))==timeline.total_frames
        checks["timeline_valid"]=True
        checks["cta_timing"]=all(overlay.start>=timeline.total_frames-90 and overlay.end<=timeline.total_frames for overlay in timeline.overlays if overlay.kind=="cta")
        checks["ad_window"]=all(450<=slot.start<slot.end<=600 and 120<=slot.end-slot.start<=150 for slot in timeline.slots if slot.kind=="ad" and slot.purpose=="integration")
    decode=subprocess.run(["ffmpeg","-v","info","-xerror","-i",str(path),"-vf","blackdetect=d=0.12:pix_th=0.04", "-f","null","-"],capture_output=True,encoding="utf-8",errors="replace",timeout=600)
    black=[list(map(float,x)) for x in re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)",decode.stderr)]
    checks["decode"]=decode.returncode==0
    checks["no_black_intervals"]=not black
    audio_metrics=loudness(path)
    checks["true_peak"]=audio_metrics["input_tp"] is None or audio_metrics["input_tp"]<=-1.0
    result={"technical_pass":all(checks.values()),"checks":checks,"black_intervals":black,
            "audio_measured":audio_metrics,"aac_requested_bitrate":192000,"aac_actual_bitrate":audio.get("bit_rate"),
            "duration":duration,"expected_frames":timeline.total_frames if timeline else None,
            "full_visual_playback":False,"listening_reviewed":False,"publish_ready":False,
            "note":"Technical checks cannot certify semantic quality, privacy or legal compliance."}
    atomic_json(path.parent/"qa_report.json",result)
    return result
