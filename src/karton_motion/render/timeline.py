from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from typing import Literal
from pydantic import Field, model_validator
from ..config import Strict, Config
from ..domain.media import (
    AssetRef, AudioLayer, Caption, CropPoint, HookVariant, RenderStyle,
    SourceRef, TextOverlay, Timestamp,
)
from ..framing.privacy import MaskTrack


FPS = 30


def frame(seconds: float | str) -> int:
    return int((Decimal(str(seconds)) * FPS).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class Clip(Strict):
    source_id: str = "source-1"
    source_start: float = Field(ge=0)
    source_end: float = Field(gt=0)
    output_start: int = Field(ge=0)
    output_end: int = Field(gt=0)
    speed: float = Field(1, gt=0, le=4)
    layout: Literal["fit", "crop", "vertical", "cinema", "split"] = "fit"
    source_in: Timestamp | None = None
    source_out: Timestamp | None = None
    crop: list[CropPoint] = Field(default_factory=list)
    reason: str = ""
    transition: Literal["cut"] = "cut"

    @model_validator(mode="after")
    def interval(self):
        if self.source_end <= self.source_start or self.output_end <= self.output_start:
            raise ValueError("Пустой интервал таймлайна")
        expected = frame((self.source_end - self.source_start) / self.speed)
        if abs(expected - (self.output_end - self.output_start)) > 1:
            raise ValueError("source→output длительность не совпадает")
        if (self.source_in is None) != (self.source_out is None):
            raise ValueError("Both source PTS boundaries must be present")
        if self.source_in is not None:
            if self.source_out.seconds() <= self.source_in.seconds():
                raise ValueError("Source PTS interval must be nonempty")
            for stamp, seconds in ((self.source_in, self.source_start), (self.source_out, self.source_end)):
                tick = stamp.time_base_num / stamp.time_base_den
                if abs(float(stamp.seconds()) - seconds) > tick + 1e-8:
                    raise ValueError("Source seconds and PTS disagree")
        if self.crop:
            keys = [point.frame for point in self.crop]
            if keys != sorted(set(keys)) or keys[0] != self.output_start or keys[-1] != self.output_end:
                raise ValueError("Crop keys must cover the entire clip including its end boundary")
        return self

    def source_to_frame(self, seconds: float) -> int:
        if not self.source_start <= seconds <= self.source_end:
            raise ValueError("Точка вне исходного интервала")
        return min(self.output_end, self.output_start + frame((seconds - self.source_start) / self.speed))


class Slot(Strict):
    start: int
    end: int
    kind: Literal["ad", "cta"]
    purpose: Literal["integration", "outro", "cta"] = "integration"


class Timeline(Strict):
    schema_version: Literal["2"] = "2"
    fps: Literal[30] = 30
    total_frames: int = Field(ge=1, le=5400)
    source_sha256: str
    clips: list[Clip]
    slots: list[Slot]
    sources: list[SourceRef] = Field(default_factory=list)
    captions: list[Caption] = Field(default_factory=list)
    overlays: list[TextOverlay] = Field(default_factory=list)
    masks: list[MaskTrack] = Field(default_factory=list)
    mute_intervals: list[tuple[float, float]] = Field(default_factory=list)
    audio: list[AudioLayer] = Field(default_factory=list)
    assets: list[AssetRef] = Field(default_factory=list)
    style: RenderStyle = Field(default_factory=RenderStyle)
    hooks: list[HookVariant] = Field(default_factory=list)
    selected_hook: int = Field(0, ge=0, le=2)
    selection_reason: str = ""
    selection_method: Literal["manual", "automatic", "legacy"] = "legacy"
    seed: int = 38
    ads_enabled: bool = False
    input_fingerprint: str = ""
    processor_version: str = "timeline-v2"
    review_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def migrate_v1(cls, data):
        if isinstance(data, dict) and data.get("schema_version") == "1":
            data = dict(data, schema_version="2", selection_method="legacy")
            data["review_reasons"] = ["Migrated v1 timeline: rebuild to embed captions, assets and crop"]
            data["slots"] = [dict(slot, purpose="outro" if slot["kind"] == "ad" and slot["start"] >= 600 else "integration") for slot in data.get("slots", [])]
        return data

    @model_validator(mode="after")
    def coherent(self):
        cursor = 0
        for clip in self.clips:
            if clip.output_start != cursor:
                raise ValueError("Разрыв или перекрытие клипов")
            cursor = clip.output_end
        if cursor != self.total_frames:
            raise ValueError("Клипы не заполняют таймлайн")
        for i, slot in enumerate(self.slots):
            if not 0 <= slot.start < slot.end <= cursor:
                raise ValueError("Слой вне таймлайна")
            for other in self.slots[i+1:]:
                if max(slot.start, other.start) < min(slot.end, other.end):
                    raise ValueError("CTA и реклама пересекаются")
            if slot.kind == "ad" and slot.purpose == "integration":
                if not 450 <= slot.start < slot.end <= 600 or not 120 <= slot.end-slot.start <= 150:
                    raise ValueError("Ad integration must occupy 120–150 frames inside [450, 600)")
        if self.ads_enabled and not any(s.kind == "ad" and s.purpose == "integration" for s in self.slots):
            raise ValueError("Enabled campaign requires an integration inside 15–20 seconds")
        ids = [source.id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate source IDs")
        if ids and any(clip.source_id not in ids for clip in self.clips):
            raise ValueError("Clip references an unknown source")
        for item in [*self.captions, *self.overlays, *self.audio]:
            if not 0 <= item.start < item.end <= self.total_frames:
                raise ValueError("Layer exceeds the timeline")
        for left, right in zip(self.captions, self.captions[1:]):
            if right.start < left.end:
                raise ValueError("Overlapping captions require an explicit two-speaker composition")
        for overlay in self.overlays:
            if overlay.kind == "cta" and overlay.start < self.total_frames-90:
                raise ValueError("Final CTA must be within the last three seconds")
        if self.hooks and (len(self.hooks) != 3 or self.selected_hook >= len(self.hooks)):
            raise ValueError("Exactly three hook variants are required")
        return self


def slots(config: Config, total: int) -> list[Slot]:
    campaign = config.campaign
    result = []
    if not campaign.enabled:
        return [Slot(start=total-90, end=total, kind="cta", purpose="cta")] if config.editing.end_cta else []
    if campaign.placement in ("middle", "both"):
        result.append(Slot(start=frame(campaign.start), end=frame(campaign.start + campaign.duration), kind="ad"))
    if campaign.placement in ("end", "both"):
        result.append(Slot(start=total-frame(campaign.duration), end=total, kind="ad", purpose="outro"))
        # The end campaign owns its CTA; no second text layer is added on top.
    else:
        result.append(Slot(start=total-90, end=total, kind="cta", purpose="cta"))
    return result
