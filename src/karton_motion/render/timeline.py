from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from typing import Literal
from pydantic import Field, model_validator
from ..config import Strict, Config


FPS = 30


def frame(seconds: float | str) -> int:
    return int((Decimal(str(seconds)) * FPS).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class Clip(Strict):
    source_start: float = Field(ge=0)
    source_end: float = Field(gt=0)
    output_start: int = Field(ge=0)
    output_end: int = Field(gt=0)
    speed: float = Field(1, gt=0, le=4)
    layout: Literal["fit", "crop", "vertical"] = "fit"

    @model_validator(mode="after")
    def interval(self):
        if self.source_end <= self.source_start or self.output_end <= self.output_start:
            raise ValueError("Пустой интервал таймлайна")
        expected = frame((self.source_end - self.source_start) / self.speed)
        if abs(expected - (self.output_end - self.output_start)) > 1:
            raise ValueError("source→output длительность не совпадает")
        return self

    def source_to_frame(self, seconds: float) -> int:
        if not self.source_start <= seconds <= self.source_end:
            raise ValueError("Точка вне исходного интервала")
        return min(self.output_end, self.output_start + frame((seconds - self.source_start) / self.speed))


class Slot(Strict):
    start: int
    end: int
    kind: Literal["ad", "cta"]


class Timeline(Strict):
    schema_version: str = "1"
    fps: Literal[30] = 30
    total_frames: int = Field(ge=600, le=1350)
    source_sha256: str
    clips: list[Clip]
    slots: list[Slot]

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
        return self


def slots(config: Config, total: int) -> list[Slot]:
    campaign = config.campaign
    result = []
    if campaign.placement in ("middle", "both"):
        result.append(Slot(start=frame(campaign.start), end=frame(campaign.start + campaign.duration), kind="ad"))
    if campaign.placement in ("end", "both"):
        result.append(Slot(start=total-frame(campaign.duration), end=total, kind="ad"))
        # The end campaign owns its CTA; no second text layer is added on top.
    else:
        result.append(Slot(start=total-90, end=total, kind="cta"))
    return result
