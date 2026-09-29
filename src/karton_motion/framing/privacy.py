from __future__ import annotations

from bisect import bisect_right
from typing import Literal
from pathlib import Path
from PIL import ImageDraw
from pydantic import Field,model_validator
from ..config import Strict
from ..util import read_json,atomic_json,digest


class MaskPoint(Strict):
    time: float = Field(ge=0)
    box: tuple[float,float,float,float]

    @model_validator(mode="after")
    def bounds(self):
        x,y,w,h=self.box
        if min(x,y)<0 or min(w,h)<=0 or x+w>1.001 or y+h>1.001:
            raise ValueError("Некорректная маска; нужны source xywh в долях кадра")
        return self


class MaskTrack(Strict):
    id: str
    kind: str
    start: float
    end: float
    padding: float = Field(0.015,ge=0.005,le=0.1)
    keyframes: list[MaskPoint] = Field(min_length=2)

    @model_validator(mode="after")
    def ordered(self):
        ts=[k.time for k in self.keyframes]
        if ts!=sorted(set(ts)) or ts[0]>self.start or ts[-1]<self.end or self.end<=self.start:
            raise ValueError("Маска должна покрывать весь интервал, с упорядоченными ключами")
        return self

    def box_at(self,seconds):
        times=[p.time for p in self.keyframes]
        index=min(max(bisect_right(times,seconds)-1,0),len(times)-2)
        a,b=self.keyframes[index:index+2]
        t=max(0,min(1,(seconds-a.time)/(b.time-a.time)))
        return tuple(x+(y-x)*t for x,y in zip(a.box,b.box))


class Masks(Strict):
    schema_version: str = "1"
    source_sha256: str
    review_status: Literal["needs_review","reviewed"] = "needs_review"
    reviewed_intervals: list[list[float]] = []
    tracks: list[MaskTrack]
    mute_intervals: list[list[float]] = []
    notes: list[str] = []

    def reviewed(self,start,end):
        return self.review_status=="reviewed" and any(a<=start and b>=end for a,b in self.reviewed_intervals)


def load_masks(path: Path | None,source_hash: str):
    if not path or not path.is_file():
        raise ValueError("Нет карты масок: выполните privacy-plan и проверьте локальные маски")
    masks=Masks.model_validate(read_json(path))
    if masks.source_sha256!=source_hash:
        raise ValueError("Карта масок относится к другому исходнику")
    return masks


def apply_masks(image,seconds,masks: Masks):
    out=image.copy();draw=ImageDraw.Draw(out)
    width,height=out.size
    for track in masks.tracks:
        if not track.start<=seconds<track.end:continue
        x,y,w,h=track.box_at(seconds);p=track.padding
        draw.rectangle((max(0,int((x-p)*width)),max(0,int((y-p)*height)),
                        min(width,int((x+w+p)*width)+1),min(height,int((y+h+p)*height)+1)),fill="#18221C")
    return out


def propose_masks(config):
    """Rebuild the common timeline with OCR, tracking and text/speech redaction."""
    from ..editorial.prepare import make_plans
    result = make_plans(config)
    return {"reels": len(result["plans"]), "status": "planned_with_privacy_proposals",
            "review_required": True, "directory": str(config.work_dir/"local/plans")}
