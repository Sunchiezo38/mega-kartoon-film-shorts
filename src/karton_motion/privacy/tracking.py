"""Track detected private regions in source coordinates, before any crop.

OCR is sampled; tracking visits every decoded frame in both directions within
each shot. A lost track becomes an opaque full-frame mask until the shot edge.
That visible quality fallback is reported, never silently treated as a review.
"""
from __future__ import annotations

import re
from pathlib import Path
import cv2
import numpy as np

from ..framing.privacy import MaskPoint, MaskTrack
from .ocr import LocalOCR
from .text import find_private


FIELD_HINT = re.compile(r"\b(?:e-?mail|телефон|phone|mobile|карта|card|ФИО|full\s+name|passport|паспорт|пароль|password|баланс|balance)\s*[:=]", re.IGNORECASE)


def overlap_fraction(box, covering):
    x, y, w, h = box
    a, b, c, d = covering
    intersection = max(0, min(x+w, a+c)-max(x, a))*max(0, min(y+h, b+d)-max(y, b))
    return intersection / max(1e-9, w*h)


def expanded(box, padding=.012):
    x, y, w, h = box
    a, b = max(0, x-padding), max(0, y-padding)
    return (a, b, min(1, x+w+padding)-a, min(1, y+h+padding)-b)


def private_regions(entries):
    result = []
    for item in entries:
        findings = find_private(item["text"])
        labelled = bool(FIELD_HINT.search(item["text"]))
        if not findings and not labelled:
            continue
        result.append({"box": tuple(item["box"]), "kind": findings[0].kind if findings else "labelled_private_field",
                       "confidence": float(item["confidence"])})
        if labelled:
            # Form labels and values can be separate OCR regions. Cover the
            # adjacent field even if its value was not recognized correctly.
            x, y, w, h = item["box"]
            for other in entries:
                if other is item:
                    continue
                a, b, c, d = other["box"]
                same_row = abs((b+d/2)-(y+h/2)) < max(h, d)*.65 and 0 <= a-(x+w) < .25
                below = 0 <= b-(y+h) < max(.025, h*1.3) and abs(a-x) < .05
                if same_row or below:
                    result.append({"box": tuple(other["box"]), "kind": "adjacent_private_field",
                                   "confidence": float(other["confidence"])})
    return result


def qr_regions(image, detector):
    try:
        found, points = detector.detectMulti(image)
    except cv2.error:
        return []
    if not found or points is None:
        return []
    height, width = image.shape[:2]
    result = []
    for quad in points:
        x, y = quad.min(axis=0)
        right, bottom = quad.max(axis=0)
        result.append({"box": (float(x/width), float(y/height), float((right-x)/width), float((bottom-y)/height)),
                       "kind": "potential_private_qr", "confidence": .8})
    return result


def quad_from_box(box, shape):
    height, width = shape
    x, y, w, h = box
    return np.array([[x*width, y*height], [(x+w)*width, y*height],
                     [(x+w)*width, (y+h)*height], [x*width, (y+h)*height]], np.float32)


def box_from_quad(quad, shape):
    height, width = shape
    a, b = np.maximum(quad.min(axis=0), [0, 0])
    c, d = np.minimum(quad.max(axis=0), [width, height])
    if c-a < 2 or d-b < 2:
        return None
    return (float(a/width), float(b/height), float((c-a)/width), float((d-b)/height))


def flow_step(before, after, quad):
    mask = np.zeros(before.shape, np.uint8)
    cv2.fillConvexPoly(mask, np.round(quad).astype(np.int32), 255)
    points = cv2.goodFeaturesToTrack(before, maxCorners=80, qualityLevel=.008, minDistance=3, mask=mask, blockSize=3)
    if points is None or len(points) < 6:
        return None, 0.0
    options = {"winSize": (21, 21), "maxLevel": 3,
               "criteria": (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, .01)}
    following, status, _ = cv2.calcOpticalFlowPyrLK(before, after, points, None, **options)
    if following is None:
        return None, 0.0
    reverse, reverse_status, _ = cv2.calcOpticalFlowPyrLK(after, before, following, None, **options)
    if reverse is None:
        return None, 0.0
    good = (status[:, 0] == 1) & (reverse_status[:, 0] == 1) & (np.linalg.norm(points[:, 0]-reverse[:, 0], axis=1) < 1.2)
    if int(good.sum()) < 6:
        return None, 0.0
    transform, inliers = cv2.estimateAffinePartial2D(points[good], following[good], method=cv2.RANSAC,
                                                  ransacReprojThreshold=1.8, maxIters=500, confidence=.99)
    if transform is None or inliers is None:
        return None, 0.0
    confidence = float(inliers.sum())/len(points)
    scale = float(np.hypot(transform[0, 0], transform[1, 0]))
    rotation = abs(float(np.arctan2(transform[1, 0], transform[0, 0])))
    if confidence < .55 or not .75 <= scale <= 1.25 or rotation > .26:
        return None, confidence
    following_quad = cv2.transform(quad[None], transform)[0]
    if box_from_quad(following_quad, after.shape) is None:
        return None, confidence
    return following_quad, confidence


def track_region(frames, times, seed_index, region, start, end, track_id):
    boxes = [None]*len(frames)
    boxes[seed_index] = tuple(region["box"])
    minimum = 1.0
    uncertain = []
    for direction in (-1, 1):
        index = seed_index
        quad = quad_from_box(region["box"], frames[seed_index].shape)
        while 0 <= index+direction < len(frames):
            next_index = index+direction
            following, confidence = flow_step(frames[index], frames[next_index], quad)
            minimum = min(minimum, confidence)
            if following is None:
                boundary = 0 if direction < 0 else len(frames)-1
                low, high = sorted((next_index, boundary))
                for missing in range(low, high+1):
                    boxes[missing] = (0.0, 0.0, 1.0, 1.0)
                uncertain.append([start if direction < 0 else times[next_index],
                                  times[index] if direction < 0 else end])
                break
            quad = following
            boxes[next_index] = box_from_quad(quad, frames[next_index].shape)
            index = next_index
    # Pad a frame on each side of a failed interval as well: interpolation must
    # never progressively uncover a lost object at the failure boundary.
    for index, box in enumerate(list(boxes)):
        if box == (0.0, 0.0, 1.0, 1.0):
            for neighbor in (index-1, index+1):
                if 0 <= neighbor < len(boxes):
                    boxes[neighbor] = (0.0, 0.0, 1.0, 1.0)
    keys = [MaskPoint(time=start, box=boxes[0])]
    keys.extend(MaskPoint(time=timestamp, box=box) for timestamp, box in zip(times, boxes) if start < timestamp < end)
    keys.append(MaskPoint(time=end, box=boxes[-1]))
    return MaskTrack(id=track_id, kind=region["kind"], start=start, end=end, padding=.018, keyframes=keys), {
        "track_id": track_id, "kind": region["kind"], "ocr_confidence": region["confidence"],
        "minimum_flow_confidence": minimum, "uncertain_intervals": uncertain,
        "fallback": "opaque_full_frame" if uncertain else None, "visited_frames": len(frames),
        "human_review_required": True,
    }


def scan_shot(capture, start, end, ocr, qr, sample_fps, shot_index):
    capture.set(cv2.CAP_PROP_POS_MSEC, start*1000)
    frames, times, samples = [], [], []
    next_sample = start
    while True:
        ok, image = capture.read()
        if not ok:
            break
        seconds = float(capture.get(cv2.CAP_PROP_POS_MSEC)/1000)
        if seconds >= end:
            break
        if seconds < start-1e-5:
            continue
        if times and seconds <= times[-1]:
            raise ValueError("Privacy tracking requires monotonically increasing decoded timestamps")
        height, width = image.shape[:2]
        gray = cv2.cvtColor(cv2.resize(image, (min(640, width), round(height*min(640, width)/width))), cv2.COLOR_BGR2GRAY)
        frames.append(gray)
        times.append(seconds)
        if seconds+1e-5 >= next_sample:
            entries = ocr(image)
            regions = private_regions(entries) + qr_regions(image, qr)
            samples.append({"index": len(frames)-1, "seconds": seconds, "regions": regions,
                            "text_regions": len(entries), "uncertain_text_regions": sum(item["confidence"] < .75 for item in entries)})
            next_sample = seconds+1/sample_fps
    if not frames:
        raise ValueError("Privacy scan could not decode a selected source interval")
    tracks, reports = [], []
    for sample in samples:
        for region in sample["regions"]:
            if any(overlap_fraction(region["box"], expanded(track.box_at(sample["seconds"]), track.padding)) > .95 for track in tracks):
                continue
            track, report = track_region(frames, times, sample["index"], region, start, end,
                                         f"auto-shot-{shot_index:03d}-region-{len(tracks):03d}")
            tracks.append(track)
            reports.append(report)
    return tracks, {"source_interval": [start, end], "decoded_frames": len(frames), "ocr_samples": len(samples),
                    "text_regions": sum(item["text_regions"] for item in samples),
                    "uncertain_text_regions": sum(item["uncertain_text_regions"] for item in samples),
                    "detected_private_regions": sum(len(item["regions"]) for item in samples), "tracks": reports}


def scan_visual(source: Path, intervals: list[tuple[float, float]], model_dir: Path, *, sample_fps=2.0, threads=4):
    ocr = LocalOCR(model_dir, threads=threads)
    qr = cv2.QRCodeDetector()
    capture = cv2.VideoCapture(str(source))
    tracks, shots = [], []
    try:
        for index, (start, end) in enumerate(intervals):
            shot_tracks, report = scan_shot(capture, start, end, ocr, qr, sample_fps, index)
            tracks.extend(shot_tracks)
            shots.append(report)
    finally:
        capture.release()
    return tracks, {"method": "sampled local OCR and QR detection; bidirectional optical flow on every decoded shot frame",
                    "shots": shots, "sample_fps": sample_fps, "model_manifest": ocr.manifest,
                    "human_review_required": True, "privacy_certified": False,
                    "limits": ["OCR can miss small, obscured, rotated or unfamiliar text", "Names without a private field label require contextual review",
                               "Sampled OCR can miss a short appearance between samples", "Optical flow checks are evidence, not proof of complete masking"]}
