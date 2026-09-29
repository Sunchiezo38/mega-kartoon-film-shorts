"""Validated, version-bound local timeline edits used by UI and final rendering."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
from pydantic import Field

from ..config import Strict
from ..domain.media import Caption, CropPoint
from ..framing.privacy import MaskTrack
from ..privacy.text import redact_tree
from ..render.timeline import Timeline
from ..util import atomic_json, read_json, digest


class CropEdit(Strict):
    clip: int = Field(ge=0)
    layout: Literal["fit", "crop", "cinema", "split", "vertical"]
    center_x: float = Field(.5, ge=0, le=1)
    center_y: float = Field(.5, ge=0, le=1)
    width: float = Field(1, gt=0, le=1)
    secondary_x: float = Field(.75, ge=0, le=1)
    secondary_y: float = Field(.5, ge=0, le=1)


class Edits(Strict):
    schema_version: Literal["1"] = "1"
    base_timeline_sha256: str
    selected_hook: int | None = Field(None, ge=0, le=2)
    captions: list[Caption] | None = None
    crops: list[CropEdit] = Field(default_factory=list, max_length=300)
    additional_masks: list[MaskTrack] = Field(default_factory=list, max_length=100)


def edited_timeline(timeline: Timeline, edits: Edits):
    result = timeline.model_copy(deep=True)
    if edits.selected_hook is not None:
        if len(result.hooks) != 3:
            raise ValueError("This timeline does not contain three hooks")
        result.selected_hook = edits.selected_hook
        for overlay in result.overlays:
            if overlay.kind == "hook":
                overlay.text = result.hooks[edits.selected_hook].text
    if edits.captions is not None:
        result.captions = edits.captions
        from ..privacy.text import find_private
        for cue in edits.captions:
            if find_private(cue.text):
                for clip in result.clips:
                    a,b=max(cue.start,clip.output_start),min(cue.end,clip.output_end)
                    if b>a:
                        result.mute_intervals.append((max(clip.source_start,clip.source_start+(a-clip.output_start)/30*clip.speed-.12),
                                                      min(clip.source_end,clip.source_start+(b-clip.output_start)/30*clip.speed+.12)))
    for item in edits.crops:
        if item.clip >= len(result.clips):
            raise ValueError("Crop edit refers to an unknown shot")
        clip = result.clips[item.clip]
        clip.layout = item.layout
        clip.crop = [CropPoint(frame=number, center_x=item.center_x, center_y=item.center_y, width=item.width,
                              secondary_x=item.secondary_x if item.layout == "split" else None,
                              secondary_y=item.secondary_y if item.layout == "split" else None)
                     for number in (clip.output_start, clip.output_end)]
        clip.reason = "Manual framing adjustment in the local editor"
    result.masks = [*result.masks, *edits.additional_masks]
    result.review_reasons = [*result.review_reasons, "Edited version requires a new review; previous approval does not apply"]
    result.input_fingerprint = ""
    return Timeline.model_validate(redact_tree(result.model_dump(mode="json")))


def save_revision(base: Path, edits: Edits, target: Path):
    if digest(base) != edits.base_timeline_sha256:
        raise ValueError("The base timeline changed; reopen the current version before editing")
    original = Timeline.model_validate(read_json(base))
    timeline = edited_timeline(original, edits)
    atomic_json(target, {"schema_version": "1", "base_timeline_sha256": edits.base_timeline_sha256,
                         "source_sha256": timeline.source_sha256, "timeline": timeline.model_dump(mode="json")})
    return timeline


def load_revision(path: Path, source_hash: str):
    raw = read_json(path)
    if raw.get("schema_version") != "1" or raw.get("source_sha256") != source_hash:
        raise ValueError("Editorial revision does not match the source")
    timeline = Timeline.model_validate(raw["timeline"])
    if timeline.source_sha256 != source_hash:
        raise ValueError("Editorial timeline source mismatch")
    return timeline
