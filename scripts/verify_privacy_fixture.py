"""Check synthetic ground truth against the actual encoded output and exports."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import cv2
import numpy as np

from karton_motion.jobs.fingerprints import safe_artifact
from karton_motion.privacy.tracking import overlap_fraction, expanded
from karton_motion.privacy.ocr import LocalOCR
from karton_motion.privacy.text import find_private
from karton_motion.render.timeline import Timeline
from karton_motion.util import read_json, atomic_json, digest


def verify(job, fixture):
    pointer = read_json(job/"result.json")
    folder = safe_artifact(job, pointer["directory"])/"reel-01"
    timeline = Timeline.model_validate(read_json(folder/"timeline.json"))
    truth = read_json(fixture/"ground-truth.json")
    if timeline.source_sha256 != truth["source_sha256"] or any(clip.layout != "fit" for clip in timeline.clips):
        raise ValueError("This fixture verifier expects the matching synthetic source in fit layout")
    cap = cv2.VideoCapture(str(folder/"video.mp4"))
    geometry_misses, pixel_misses, detected_after_mask = [], [], []
    ocr = LocalOCR(Path(__file__).resolve().parents[1]/"models/ocr")
    try:
        for row in truth["frames"]:
            ok, image = cap.read()
            if not ok:
                raise ValueError("Rendered fixture ended early")
            seconds = row["seconds"]
            for region_index, box in enumerate(row["boxes"]):
                cover = max((overlap_fraction(box, expanded(track.box_at(seconds), track.padding))
                             for track in timeline.masks if track.start <= seconds < track.end), default=0)
                if cover < .99:
                    geometry_misses.append({"frame": row["frame"], "region": region_index, "fraction": cover})
                # The synthetic 1280x720 source is fitted to 1080x608, y=656.
                # An opaque area stays nearly uniform after H.264 compression.
                x, y, width, height = box
                left, right = round(x*1080)+4, round((x+width)*1080)-4
                top, bottom = 656+round(y*608)+4, 656+round((y+height)*608)-4
                patch = image[top:bottom, left:right]
                variation = float(patch.std(axis=(0,1)).max())
                if variation > 6:
                    pixel_misses.append({"frame": row["frame"], "region": region_index, "maximum_channel_stddev": variation})
            if row["frame"] in (15, 45, 90, 119, 120, 150, 195, 239):
                private_count = sum(bool(find_private(item["text"])) for item in ocr(image))
                if private_count:
                    detected_after_mask.append({"frame": row["frame"], "count": private_count})
    finally:
        cap.release()
    audio = subprocess.run(["ffmpeg", "-v", "error", "-i", str(folder/"video.mp4"), "-vn", "-f", "f32le", "-ac", "2", "-ar", "48000", "pipe:1"],
                           capture_output=True, check=True, timeout=60)
    samples = np.frombuffer(audio.stdout, dtype="<f4").reshape(-1,2)
    mute_peaks = [float(np.abs(samples[round((start+.2)*48000):round((end-.2)*48000)]).max())
                  for start,end in timeline.mute_intervals if end-start > .4]
    unmuted_rms = float(np.sqrt(np.mean(samples[round(.3*48000):round(.6*48000)]**2)))
    leaked_files = []
    for path in folder.rglob("*"):
        if path.suffix.lower() not in (".json", ".md", ".html", ".txt", ".srt"):
            continue
        content = path.read_text(encoding="utf-8")
        if any(value in content for value in ("alice@example.test", "4111 1111 1111 1111", "+1 202 555 0147", "Иван Тестов")):
            leaked_files.append(path.relative_to(folder).as_posix())
    checks = {"all_240_frames_decoded": len(truth["frames"]) == 240,
              "all_960_regions_covered": not geometry_misses, "encoded_mask_regions_are_opaque": not pixel_misses,
              "sampled_ocr_cannot_read_test_identifiers": not detected_after_mask,
              "two_sensitive_phrases_muted": len(mute_peaks) == 2 and max(mute_peaks) < .001,
              "nonprivate_audio_retained": unmuted_rms > .005, "no_identifiers_in_text_exports": not leaked_files}
    result = {"synthetic": True, "video_sha256": digest(folder/"video.mp4"), "passed": all(checks.values()), "checks": checks,
              "decoded_frames": 240, "checked_regions": 960, "geometry_misses": geometry_misses, "pixel_misses": pixel_misses,
              "ocr_detections_after_mask": detected_after_mask, "mute_peak_amplitudes": mute_peaks,
              "nonprivate_audio_rms": unmuted_rms, "leaked_text_files": leaked_files,
              "full_visual_playback": False, "human_listening": False,
              "limits": "Proves this known synthetic fixture only; does not certify arbitrary private data detection"}
    atomic_json(fixture/"acceptance.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", type=Path)
    parser.add_argument("--fixture", type=Path, default=Path("local/privacy-fixture"))
    args = parser.parse_args()
    raise SystemExit(0 if verify(args.job, args.fixture) else 1)
