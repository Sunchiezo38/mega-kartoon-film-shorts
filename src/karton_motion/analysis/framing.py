"""Shot-aware local face sampling and bounded, serialized crop trajectories."""
from __future__ import annotations

from bisect import bisect_right
from fractions import Fraction
from pathlib import Path
import re
import subprocess
import cv2
import numpy as np
from ..config import Config
from ..domain.media import CropPoint, Timestamp
from ..framing.composition import CropMotion
from ..render.timeline import Clip, frame
from ..storage.cache import Cache
from ..util import digest

VERSION = "shot-face-crop-v4-pts-headroom"


def shot_boundaries(source: Path, start: float, end: float) -> list[float]:
    command = ["ffmpeg", "-hide_banner", "-v", "info", "-ss", str(start), "-t", str(end-start),
               "-i", str(source), "-an", "-vf", "scale=320:-2,select='gt(scene,0.24)',showinfo", "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    if result.returncode:
        raise RuntimeError("Unable to detect source shot boundaries")
    times = [start+float(value) for value in re.findall(r"pts_time:([0-9.]+)", result.stderr)]
    cuts = [start]
    for point in times:
        if point-cuts[-1] >= 2/30 and end-point >= 2/30:
            cuts.append(point)
    return [*cuts, end]


def face_samples(config: Config, start: float, end: float) -> tuple[list[dict], dict]:
    path = config.models.face_detector
    if not path.is_file():
        return [], {"backend": "none", "fallback": "Face model missing; keep full source frame"}
    detector = cv2.FaceDetectorYN.create(str(path), "", (640, 320), config.reframe.min_face_confidence, 0.3, 5000)
    capture = cv2.VideoCapture(str(config.source))
    capture.set(cv2.CAP_PROP_POS_MSEC, start*1000)
    samples = []
    next_sample = start
    previous_pts = None
    try:
        while True:
            ok = capture.grab()
            if not ok:
                break
            seconds = capture.get(cv2.CAP_PROP_POS_MSEC)/1000
            if previous_pts is not None and seconds <= previous_pts:
                return [], {"backend": "none", "fallback": "Decoder did not expose increasing PTS; keep full source frame"}
            previous_pts = seconds
            if seconds >= end:
                break
            if seconds+1e-6 >= next_sample:
                ok, bgr = capture.retrieve()
                if not ok:
                    break
                height, width = bgr.shape[:2]
                scaled_width = 640
                scaled_height = round(height*scaled_width/width)
                small = cv2.resize(bgr, (scaled_width, scaled_height))
                detector.setInputSize((scaled_width, scaled_height))
                _, faces = detector.detect(small)
                found = []
                for row in faces if faces is not None else []:
                    x,y,w,h = map(float, row[:4])
                    if w*h < scaled_width*scaled_height*0.002:
                        continue
                    found.append({"box": [x/scaled_width,y/scaled_height,w/scaled_width,h/scaled_height],
                                  "confidence": float(row[-1])})
                samples.append({"seconds": round(seconds, 6), "faces": found})
                next_sample = seconds+1/config.reframe.sample_fps
    finally:
        capture.release()
    return samples, {"backend": "opencv-yunet-cpu", "model_sha256": digest(path),
                     "requested_sample_fps": config.reframe.sample_fps, "samples": len(samples),
                     "timestamps": "decoded presentation timestamps, not frame index / nominal fps",
                     "limits": "Face detection does not identify the active speaker or guarantee action coverage"}


def split_headroom(primary: list[list[float]], secondary: list[list[float]],
                   crop_width: float, source_aspect: float) -> tuple[float, float, float]:
    """Hold a stable vertical window containing both subjects' full shot motion.

    Face boxes exclude hair. Reserve forehead/chin margins and use the entire
    observed trajectory so a slowly following camera cannot crop a rising head.
    Horizontal following remains independently smoothed for each subject.
    """
    bounds = []
    for boxes in (primary, secondary):
        if boxes:
            top = max(0, min(box[1]-.30*box[3] for box in boxes))
            bottom = min(1, max(box[1]+1.15*box[3] for box in boxes))
            bounds.append((top, bottom))
        else:
            bounds.append((0, 1))
    panel_aspect = 1080/600
    required_height = min(1, max(bottom-top for top, bottom in bounds)+.04)
    crop_width = min(1, panel_aspect/source_aspect,
                     max(crop_width, required_height*panel_aspect/source_aspect))
    actual_height = crop_width*source_aspect/panel_aspect
    centers = [min(1-actual_height/2, max(actual_height/2, (top+bottom)/2))
               for top, bottom in bounds]
    return crop_width, *centers


def _tick(seconds: float, time_base: Fraction) -> Timestamp:
    value = Fraction(str(seconds))/time_base
    ticks = (value.numerator*2+value.denominator)//(2*value.denominator)
    return Timestamp(ticks=ticks,time_base_num=time_base.numerator,time_base_den=time_base.denominator)


def build_clips(config: Config, start: float, end: float, video: dict, source_hash: str) -> tuple[list[Clip], dict]:
    cache = Cache(config.work_dir/"cache")
    settings = {"start": start, "end": end, "reframe": config.reframe.model_dump(),
                "profile": config.content_profile,
                "model": digest(config.models.face_detector) if config.models.face_detector.is_file() else None}
    key = cache.key("framing",source_hash,settings,VERSION)
    saved = cache.get("framing",key)
    if saved:
        return [Clip.model_validate(item) for item in saved["clips"]], {**saved["report"],"cache_hit": True}
    cuts = shot_boundaries(config.source,start,end)
    samples, report = face_samples(config,start,end)
    time_base = Fraction(video["time_base"])
    width, height = video["width"],video["height"]
    clips = []
    for left,right in zip(cuts,cuts[1:]):
        first,last = frame(left-start),frame(right-start)
        if last <= first:
            continue
        inside = [sample for sample in samples if left <= sample["seconds"] < right]
        face_frames = [sample for sample in inside if sample["faces"]]
        mode = config.reframe.mode
        if config.content_profile in ("screen","math"):
            layout,reason = "fit","Full frame retained for formulas, text or interface"
        elif abs(width/height-9/16) < 0.03:
            layout,reason = "vertical","Source is already vertical"
        elif mode != "auto":
            layout,reason = mode,"Explicit framing setting"
        elif len(face_frames) >= max(1,len(inside)*0.4):
            multi = sum(len(sample["faces"]) >= 2 and abs(sample["faces"][0]["box"][0]-sample["faces"][1]["box"][0]) > 0.26 for sample in face_frames)
            if multi > len(face_frames)*0.4:
                layout,reason = "split","Two separated faces: preserve both in stacked subject windows"
            else:
                layout,reason = "cinema","Portrait subject window with original shot boundaries and smoothed tracking"
        else:
            layout,reason = "fit","Insufficient subject evidence: preserve the full action"
        crop_width = min(1,height*(9/16 if layout=="crop" else 1080/1240)/width)
        if layout=="split":
            crop_width=min(.48,max(.32,float(np.median([max(face["box"][2] for face in sample["faces"])*3.2 for sample in face_frames]))))
        centers = []
        primary_boxes, secondary_boxes = [], []
        previous = config.reframe.center
        previous_y=.5;second_x=.5;second_y=.5
        for sample in inside:
            faces = sample["faces"]
            if faces:
                if not centers:
                    face = max(faces,key=lambda item:item["box"][2]*item["box"][3])
                else:
                    face = min(faces,key=lambda item:abs(item["box"][0]+item["box"][2]/2-previous))
                box = face["box"]
                target = box[0]+box[2]/2
                # Resist switching to a different face mid-shot.
                if not centers or abs(target-previous) < 0.3:
                    previous = target
                if layout=="split":
                    primary_boxes.append(box)
                    previous_y=box[1]+box[3]/2+.08
                    other=[item for item in faces if item is not face]
                    if other:
                        other=max(other,key=lambda item:item["box"][2]*item["box"][3])["box"]
                        secondary_boxes.append(other)
                        second_x=other[0]+other[2]/2;second_y=other[1]+other[3]/2+.08
            centers.append((frame(sample["seconds"]-start),previous,previous_y,second_x,second_y))
        if not centers:
            centers = [(first,config.reframe.center,.5,.5,.5)]
        if layout=="split":
            crop_width, primary_y, other_y = split_headroom(primary_boxes, secondary_boxes, crop_width, width/height)
            centers = [(number, x, primary_y, sx, other_y) for number, x, y, sx, sy in centers]
        initial = min(1-crop_width/2,max(crop_width/2,centers[0][1]))
        motion = CropMotion(initial)
        motion_y=CropMotion(centers[0][2]);secondary_x=CropMotion(centers[0][3]);secondary_y=CropMotion(centers[0][4])
        points = []
        sample_frames = [item[0] for item in centers]
        for output_frame in range(first,last+1):
            point = max(0,bisect_right(sample_frames,output_frame)-1)
            target = centers[point][1]
            value = motion.update(target,dt=1/30)
            value = min(1-crop_width/2,max(crop_width/2,value))
            cy=motion_y.update(centers[point][2],dt=1/30)
            sx=secondary_x.update(centers[point][3],dt=1/30)
            sy=secondary_y.update(centers[point][4],dt=1/30)
            points.append(CropPoint(frame=output_frame,center_x=value,center_y=cy,width=crop_width,
                                    secondary_x=sx if layout=="split" else None,secondary_y=sy if layout=="split" else None))
        clips.append(Clip(source_start=left,source_end=right,source_in=_tick(left,time_base),source_out=_tick(right,time_base),
                          output_start=first,output_end=last,layout=layout,crop=points,reason=reason))
    report.update({"shot_boundaries": cuts,"shots":len(clips),"cache_hit":False,
                   "layout_counts":{layout:sum(clip.layout==layout for clip in clips) for layout in sorted(set(clip.layout for clip in clips))}})
    cache.put("framing",key,{"clips":[clip.model_dump() for clip in clips],"report":report})
    return clips,report
