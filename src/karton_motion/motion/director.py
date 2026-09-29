from typing import Literal
from pydantic import Field, model_validator
from ..config import Config, Strict
from ..render.timeline import frame


class AdSpec(Strict):
    schema_version: str = "1"
    template: Literal["card", "editorial", "action"]
    frames: int = Field(ge=120, le=150)
    box: tuple[int,int,int,int]
    font: str
    font_bold: str
    accent: str
    brand: str
    offer: str
    full_offer: str
    cta: str
    advertiser: str
    logo: str | None = None
    temporary_brand: bool
    seed: int
    keyframes: list[dict]
    sound_cues: list[dict]
    reasons: list[str]
    manual_review: bool = False

    @model_validator(mode="after")
    def bounds(self):
        x,y,w,h=self.box
        if x<40 or x+w>1040 or y<150 or y+h>1670:
            raise ValueError("Реклама вышла из safe zone")
        if len((self.brand+" "+self.offer+" "+self.cta).split())>8:
            raise ValueError("Переполнение рекламного сообщения")
        return self


def intersect(a,b):
    ax,ay,aw,ah=a; bx,by,bw,bh=b
    return max(0,min(ax+aw,bx+bw)-max(ax,bx))*max(0,min(ay+ah,by+bh)-max(ay,by))


def direct(config: Config, important_regions=()) -> AdSpec:
    safe=config.safe_zone
    choices=[(safe.side,1000,1080-2*safe.side,610),(safe.side,430,1080-2*safe.side,610)]
    scored=[(sum(intersect(box,region) for region in important_regions),box) for box in choices]
    penalty,box=min(scored,key=lambda x:x[0])
    c=config.campaign
    n=frame(c.duration)
    return AdSpec(template=c.template,frames=n,box=box,font=str(config.font),font_bold=str(config.font_bold),
                  accent=c.accent,brand=c.brand,offer=c.offer,full_offer=c.full_offer,cta=c.cta,
                  advertiser=c.advertiser,logo=str(c.logo) if c.logo else None,
                  temporary_brand=not c.brand_confirmed,seed=config.seed,
                  keyframes=[{"frame":0,"offset_y":1050,"easing":"back-out-controlled"},
                             {"frame":9,"offset_y":0,"easing":"hold"},
                             {"frame":n-12,"offset_y":0,"easing":"cubic-in"},
                             {"frame":n,"offset_y":1050,"easing":"end"}],
                  sound_cues=[{"frame":0,"type":"soft-sweep"},{"frame":n-12,"type":"soft-exit"}],
                  reasons=["Сетка и контраст ограничены бренд-токенами", "Один оффер на всю фазу чтения",
                           "Выбрано наименьшее перекрытие важных областей"],manual_review=penalty>0)
