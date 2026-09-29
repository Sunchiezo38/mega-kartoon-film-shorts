"""Combine local visual proposals, speech mutes and explicit human annotations."""
from __future__ import annotations

from pathlib import Path

from ..framing.privacy import Masks
from ..performance import ResourceMonitor
from ..storage.cache import Cache
from ..util import digest, atomic_json, log
from .text import find_private, redact_tree


def merge_intervals(intervals):
    output = []
    # Timeline intervals deserialize as tuples while mask files use lists.
    # Normalize before sorting so merged editorial revisions accept both.
    for start, end in sorted((float(start), float(end)) for start, end in intervals):
        if end <= start:
            continue
        if output and start <= output[-1][1]:
            output[-1][1] = max(end, output[-1][1])
        else:
            output.append([start, end])
    return output


def speech_mutes(transcript, document, start, end):
    """Use complete phrase intervals when private word alignment is uncertain."""
    sources = [("asr", [{"start": row["start"], "end": row["end"], "text": row["text"]}
                        for row in transcript.get("segments", []) if row["start"] < end and row["end"] > start])]
    if document:
        sources.append(("subtitle", [{"start": row["start_ms"]/1000, "end": row["end_ms"]/1000, "text": row["text"]}
                                    for row in document["cues"] if row["start_ms"]/1000 < end and row["end_ms"]/1000 > start]))
    intervals, findings = [], []
    for origin, rows in sources:
        for index, row in enumerate(rows):
            # Also catch a field whose value continues in the next caption.
            adjacent = rows[index:index+2] if index+1 < len(rows) and rows[index+1]["start"]-row["end"] <= 1 else [row]
            text = " ".join(item["text"] for item in adjacent)
            detected = find_private(text)
            if not detected:
                continue
            offset = 0
            affected = []
            for item in adjacent:
                length = len(item["text"])
                if any(finding.start < offset+length and finding.end > offset for finding in detected):
                    affected.append(item)
                offset += length+1
            for item in affected:
                a, b = max(start, item["start"]-.12), min(end, item["end"]+.12)
                if b > a:
                    intervals.append([a, b])
                    findings.append({"origin": origin, "interval": [a, b],
                                     "categories": sorted({finding.kind for finding in detected}),
                                     "alignment": "whole phrase with 120 ms handles", "human_review_required": True})
    return merge_intervals(intervals), findings


def plan_privacy(config, analysis, episode, clips, manual: Masks, report_dir: Path):
    start, end = episode.start, episode.end
    mutes, speech = speech_mutes(analysis["transcript"], analysis.get("subtitle_document"), start, end)
    report = {"schema_version": 1, "source_interval": [start, end], "source_sha256": analysis["source_sha256"],
              "speech": speech, "visual": None, "privacy_certified": False,
              "requires_review": True, "export_text_redaction": config.privacy.redact_text,
              "limitations": ["Automatic detection cannot certify absence of private data",
                              "Spelled-out phone/card digits, unlabeled personal names and addresses require contextual review"]}
    automatic = []
    with ResourceMonitor(stage="privacy", report=report_dir/"privacy-performance.json") as meter:
        if config.privacy.scan_visual:
            manifest = config.privacy.ocr_dir/"manifest.json"
            if not manifest.is_file():
                report["visual"] = {"status": "unavailable", "reason": "Run scripts/prepare_ocr.py to install the pinned local OCR models",
                                    "quality_change": "No automatic visual masking; draft requires manual privacy review"}
            else:
                cache = Cache(config.cache_root)
                settings = {"intervals": [[clip.source_start, clip.source_end] for clip in clips],
                            "sample_fps": config.privacy.sample_fps, "model_manifest": digest(manifest),
                            "handlers": {name: digest(Path(__file__).parent/name) for name in ("tracking.py", "ocr.py", "text.py")}}
                key = cache.key("privacy-visual", analysis["source_sha256"], settings, "ocr-flow-v1")
                saved = cache.get("privacy-visual", key)
                if saved is None:
                    from .tracking import scan_visual
                    automatic, visual = scan_visual(config.source, [(clip.source_start, clip.source_end) for clip in clips],
                                                   config.privacy.ocr_dir, sample_fps=config.privacy.sample_fps,
                                                   threads=min(4, config.resources.cpu_threads))
                    saved = {"tracks": [track.model_dump() for track in automatic], "report": visual}
                    cache.put("privacy-visual", key, saved)
                    report["visual_cache_hit"] = False
                else:
                    from ..framing.privacy import MaskTrack
                    automatic = [MaskTrack.model_validate(item) for item in saved["tracks"]]
                    report["visual_cache_hit"] = True
                report["visual"] = saved["report"]
        else:
            report["visual"] = {"status": "disabled", "reason": "privacy.scan_visual is false; manual review remains required"}
    masks = manual.model_copy(deep=True)
    # Human annotations remain authoritative additions; automatic proposals
    # never erase them or mark them reviewed.
    masks.tracks = [*manual.tracks, *automatic]
    masks.mute_intervals = merge_intervals([*manual.mute_intervals, *mutes])
    if automatic or mutes:
        masks.review_status = "needs_review"
        masks.notes = [*masks.notes, "Automatic proposals were added; review the resulting version in motion and with sound"]
    report["mask_tracks"] = len(masks.tracks)
    report["mute_intervals"] = masks.mute_intervals
    report["performance"] = meter.result
    atomic_json(report_dir/"privacy.json", redact_tree(report))
    atomic_json(report_dir/"masks.json", masks.model_dump())
    log("privacy", "complete", mask_tracks=len(masks.tracks), muted_intervals=len(masks.mute_intervals),
        elapsed_sec=meter.result["elapsed_sec"], review_required=True)
    return masks, report
