from __future__ import annotations

from fractions import Fraction
from typing import Literal
from pydantic import Field, model_validator
from ..config import Strict


class Timestamp(Strict):
    """A source PTS in its original rational time base, never a frame index."""

    ticks: int = Field(ge=0)
    time_base_num: int = Field(1, gt=0)
    time_base_den: int = Field(gt=0)

    def seconds(self) -> Fraction:
        return Fraction(self.ticks * self.time_base_num, self.time_base_den)


class SourceRef(Strict):
    id: str = "source-1"
    sha256: str
    time_base_num: int = Field(1, gt=0)
    time_base_den: int = Field(gt=0)
    duration_ticks: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    title: str = ""
    rights_reference: str = ""


class CropPoint(Strict):
    """Output-frame key; center and width are fractions of the decoded source."""

    frame: int = Field(ge=0)
    center_x: float = Field(0.5, ge=0, le=1)
    center_y: float = Field(0.5, ge=0, le=1)
    width: float = Field(1, gt=0, le=1)
    secondary_x: float | None = Field(None, ge=0, le=1)
    secondary_y: float | None = Field(None, ge=0, le=1)


class Word(Strict):
    text: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    confidence: float | None = Field(None, ge=0, le=1)

    @model_validator(mode="after")
    def positive(self):
        if self.end <= self.start:
            raise ValueError("Word interval must be nonempty [start, end)")
        return self


class Caption(Strict):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=1)
    words: list[Word] = Field(default_factory=list)
    highlight: Literal["word", "phrase", "none"] = "phrase"
    origin: Literal["subtitle", "asr", "manual"] = "subtitle"

    @model_validator(mode="after")
    def bounds(self):
        if self.end <= self.start:
            raise ValueError("Caption interval must be nonempty [start, end)")
        if any(w.start < self.start or w.end > self.end for w in self.words):
            raise ValueError("Word timing falls outside its caption")
        if self.highlight == "word" and not self.words:
            raise ValueError("Word highlighting requires aligned words")
        return self


class TextOverlay(Strict):
    kind: Literal["hook", "cta", "title", "attribution", "draft"]
    text: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    # Optional line breaking is intentional, not inferred from a UI screenshot.
    animation: Literal["none", "rise", "fade"] = "fade"


class GainPoint(Strict):
    frame: int = Field(ge=0)
    db: float = Field(0, ge=-96, le=12)


class AudioLayer(Strict):
    source_id: str
    role: Literal["original", "music", "effect"] = "original"
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    gain: list[GainPoint] = Field(default_factory=list)


class AssetRef(Strict):
    id: str
    kind: Literal["font", "subtitle", "logo", "music", "outro"]
    filename: str
    sha256: str
    license_reference: str = ""


class RenderStyle(Strict):
    width: Literal[1080] = 1080
    height: Literal[1920] = 1920
    caption_size: int = Field(58, ge=36, le=84)
    caption_max_lines: Literal[1, 2] = 2
    accent: str = "#D7F75B"
    background: str = "#101115"
    title: str = ""
    crf: int = Field(18, ge=10, le=28)
    font_asset: str = "font-regular"
    font_bold_asset: str = "font-bold"


class HookVariant(Strict):
    text: str
    reason: str
    source_start: float = Field(ge=0)
    source_end: float = Field(gt=0)
