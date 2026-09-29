import json
from pathlib import Path
from ..util import run, digest


def probe(path: Path, *, timestamps=True):
    fields = "format=duration,size,start_time:stream=index,codec_type,codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,time_base,start_time,duration,nb_frames,sample_rate,channels,bit_rate:stream_side_data"
    result = json.loads(run(["ffprobe", "-v", "error", "-show_entries", fields, "-of", "json", path]))
    if any("spherical" in json.dumps(s).lower() for s in result["streams"]):
        raise ValueError("360° видео: экспортируйте плоский ракурс через Insta360 Studio")
    result["source_sha256"] = digest(path)
    if timestamps:
        text = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                    "frame=best_effort_timestamp_time", "-of", "csv=p=0", path])
        pts = []
        for line in text.splitlines():
            try:
                pts.append(float(line.split(",")[0]))
            except ValueError:
                pass
        delta = [b-a for a,b in zip(pts,pts[1:])]
        result["timestamps"] = {"frame_count": len(pts), "first": pts[0] if pts else None,
            "last": pts[-1] if pts else None, "monotonic": all(d>0 for d in delta),
            "min_step": min(delta) if delta else None, "max_step": max(delta) if delta else None,
            "distinct_steps_us": sorted({round(d*1e6) for d in delta}),
            "timing_note": "Use decoded PTS and a single 30 fps output timeline; nominal fps is not a timebase."}
    return result
