"""Strict local SRT/ASS/WebVTT import, with explicit timing and text provenance."""
from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from pathlib import Path
import re
from pydantic import Field, model_validator
from ..config import Strict
from ..util import digest

TIMING = re.compile(r"(?P<a>(?:\d{1,3}:)?\d{2}:\d{2}[.,]\d{1,3})\s*-->\s*(?P<b>(?:\d{1,3}:)?\d{2}:\d{2}[.,]\d{1,3})")


class SubtitleCue(Strict):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def nonempty(self):
        if self.end_ms <= self.start_ms:
            raise ValueError("Subtitle cue has a non-positive duration")
        return self


class SubtitleDocument(Strict):
    schema_version: int = 1
    sha256: str
    language: str
    encoding: str
    cues: list[SubtitleCue]
    warnings: list[str] = Field(default_factory=list)


def milliseconds(value: str) -> int:
    clock, decimal = value.replace(",", ".").strip().split(".")
    parts = [int(x) for x in clock.split(":")]
    if len(parts) == 2:
        parts.insert(0, 0)
    if len(parts) != 3 or not 0 <= parts[1] < 60 or not 0 <= parts[2] < 60:
        raise ValueError("Invalid subtitle timestamp")
    return (parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000 + int((decimal + "000")[:3])


def clean_text(value: str) -> str:
    # Imported styling cannot add filters, commands or executable HTML.
    value = re.sub(r"\{[^}]*\}", "", value)
    value = re.sub(r"<[^>]*>", "", value)
    value = value.replace(r"\N", "\n").replace(r"\n", "\n").replace(r"\h", " ")
    value = unescape(value)
    value = " ".join(value.replace("\x00", "").split())
    if "\ufffd" in value:
        raise ValueError("Subtitle decoding produced replacement characters")
    return value


def decode(data: bytes, encoding: str, language: str) -> tuple[str, str, list[str]]:
    warnings = []
    if encoding != "auto":
        return data.decode(encoding, errors="strict"), encoding, warnings
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16", warnings
    try:
        return data.decode("utf-8-sig"), "utf-8-sig", warnings
    except UnicodeDecodeError:
        # A declared language permits a conservative legacy encoding fallback.
        # The report retains this choice; there is no silent 'errors=replace'.
        chosen = "cp1251" if language.lower().startswith("ru") else "cp1252"
        warnings.append(f"Legacy subtitle encoding inferred as {chosen}; verify typography")
        return data.decode(chosen, errors="strict"), chosen, warnings


def _srt_vtt(text: str) -> list[SubtitleCue]:
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip()):
        lines = block.splitlines()
        timing_index = next((i for i, line in enumerate(lines) if TIMING.search(line)), None)
        if timing_index is None:
            if block.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            raise ValueError("Malformed subtitle block: missing timestamps")
        match = TIMING.search(lines[timing_index])
        content = clean_text("\n".join(lines[timing_index+1:]))
        if content:
            cues.append(SubtitleCue(start_ms=milliseconds(match["a"]), end_ms=milliseconds(match["b"]), text=content))
    return cues


def _ass(text: str) -> list[SubtitleCue]:
    fields = None
    in_events = False
    cues = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_events = line.lower() == "[events]"
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fields = [part.strip().lower() for part in line.split(":", 1)[1].split(",")]
            if not {"start", "end", "text"} <= set(fields) or fields[-1] != "text":
                raise ValueError("Unsupported ASS event format")
        if line.lower().startswith("dialogue:"):
            if not fields:
                raise ValueError("ASS dialogue precedes its Format declaration")
            parts = line.split(":", 1)[1].split(",", len(fields)-1)
            if len(parts) != len(fields):
                raise ValueError("Malformed ASS dialogue")
            event = dict(zip(fields, parts))
            if re.search(r"\\p[1-9]", event["text"]):
                continue  # ASS drawing commands are not spoken subtitles.
            content = clean_text(event["text"])
            if content:
                cues.append(SubtitleCue(start_ms=milliseconds(event["start"]), end_ms=milliseconds(event["end"]), text=content))
    return cues


def read_subtitles(path: Path, *, language="ru", encoding="auto", offset_seconds=0.0) -> SubtitleDocument:
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("Subtitle file exceeds 20 MiB")
    text, encoding, warnings = decode(path.read_bytes(), encoding, language)
    extension = path.suffix.lower()
    if extension not in (".srt", ".vtt", ".ass", ".ssa"):
        raise ValueError("Supported subtitle files: SRT, VTT, ASS/SSA")
    cues = _ass(text) if extension in (".ass", ".ssa") else _srt_vtt(text)
    if not cues:
        raise ValueError("The subtitle file contains no text cues")
    offset = round(offset_seconds * 1000)
    adjusted = []
    for cue in sorted(cues, key=lambda item: (item.start_ms, item.end_ms)):
        if cue.end_ms + offset <= 0:
            continue
        adjusted.append(SubtitleCue(start_ms=max(0, cue.start_ms+offset), end_ms=cue.end_ms+offset, text=cue.text))
    for left, right in zip(adjusted, adjusted[1:]):
        if right.start_ms < left.end_ms:
            warnings.append("Overlapping source captions require layout review")
            break
    return SubtitleDocument(sha256=digest(path), language=language, encoding=encoding, cues=adjusted, warnings=warnings)


def selected_cues(document: SubtitleDocument, start: float, end: float) -> list[SubtitleCue]:
    a, b = round(start*1000), round(end*1000)
    return [cue for cue in document.cues if cue.start_ms < b and cue.end_ms > a]


def check_coverage(document: SubtitleDocument, speech: list[dict], start: float, end: float) -> dict:
    """Speech coverage, not a demand for text during silent action sequences."""
    cues = selected_cues(document, start, end)
    spoken_ms = 0.0
    covered_ms = 0.0
    gaps = []
    for segment in speech:
        a, b = max(start, segment["start"])*1000, min(end, segment["end"])*1000
        if b <= a:
            continue
        spoken_ms += b-a
        intersections = sorted((max(a, cue.start_ms), min(b, cue.end_ms)) for cue in cues if cue.start_ms < b and cue.end_ms > a)
        intervals = []
        for x, y in intersections:
            if intervals and x <= intervals[-1][1]:
                intervals[-1][1] = max(intervals[-1][1], y)
            else:
                intervals.append([x, y])
        coverage = sum(y-x for x, y in intervals)
        covered_ms += coverage
        if coverage < 0.5*(b-a) and b-a > 600:
            gaps.append([round(a/1000, 3), round(b/1000, 3)])
    ratio = covered_ms/spoken_ms if spoken_ms else None
    return {"speech_coverage": ratio, "uncovered_speech": gaps, "subtitle_cues": len(cues),
            "passed": bool(cues) and (ratio is None or ratio >= 0.75) and not gaps}
