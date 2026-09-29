from __future__ import annotations

from functools import lru_cache
import math
from PIL import Image, ImageDraw, ImageFont
from .director import AdSpec


@lru_cache(maxsize=32)
def font(path: str, size: int):
    return ImageFont.truetype(path,size)


def wrap(text, face, width):
    words=text.split()
    lines=[]; current=""
    for word in words:
        proposed=(current+" "+word).strip()
        if face.getlength(proposed)>width and current:
            lines.append(current); current=word
        else:
            current=proposed
    if current: lines.append(current)
    if any(face.getlength(line)>width for line in lines):
        raise ValueError("Слово не помещается в текстовый блок")
    return lines


def panel(spec: AdSpec):
    _,_,w,h=spec.box
    layer=Image.new("RGBA",(w+40,h+40),(0,0,0,0))
    d=ImageDraw.Draw(layer)
    d.rounded_rectangle((16,20,w+32,h+34),radius=40,fill=(0,0,0,85))
    d.rounded_rectangle((0,0,w,h),radius=36,fill="#F5F3EA")
    accent=spec.accent
    dark="#17251D"
    if spec.template=="card":
        # Abstract monochrome geometry follows the supplied brand reference.
        # No balance, card digits, conversion rate, or personal screenshot pixels.
        card=Image.new("RGBA",(302,174),"#050505")
        cd=ImageDraw.Draw(card)
        cd.ellipse((-100,-95,205,270),fill="#272727")
        cd.polygon([(23,34),(180,34),(0,154)],fill="#050505")
        cd.polygon([(108,87),(156,142),(41,142)],fill="#050505")
        cd.text((22,24),spec.brand,font=font(spec.font_bold,40),fill="white")
        cd.line((231,139,274,139),fill="#777777",width=3)
        mask=Image.new("L",card.size,0)
        ImageDraw.Draw(mask).rounded_rectangle((0,0,301,173),radius=22,fill=255)
        card.putalpha(mask)
        layer.alpha_composite(card,(42,34))
        if spec.logo:
            logo=Image.open(spec.logo).convert("RGBA");logo.thumbnail((190,60))
            layer.alpha_composite(logo,(380,68))
    elif spec.template=="editorial":
        d.line((42,47,w-42,47),fill=dark,width=4)
        d.text((42,78),spec.brand,font=font(spec.font_bold,62),fill=dark)
        d.ellipse((w-127,94,w-62,159),fill=accent)
    else:
        d.polygon([(0,0),(w,0),(w,120),(0,180)],fill=accent)
        d.text((42,44),spec.brand,font=font(spec.font_bold,58),fill=dark)
        d.line((w-155,145,w-65,190),fill=dark,width=10)
    face=font(spec.font_bold,58)
    lines=wrap(spec.offer,face,w-84)
    if len(lines)>2:
        raise ValueError("Оффер должен занимать не более двух строк")
    for i,line in enumerate(lines):
        d.text((42,246+i*76),line,font=face,fill=dark)
    d.rounded_rectangle((42,443,w-42,532),radius=20,fill=accent)
    cf=font(spec.font_bold,40)
    d.text((68,458),spec.cta,font=cf,fill=dark)
    legal="Реклама"+(" · "+spec.advertiser if spec.advertiser else "")
    legal_lines=wrap(legal,font(spec.font,24),w-84)
    if len(legal_lines)>2:
        raise ValueError("Сведения о рекламодателе не помещаются; нужен другой layout")
    for i,line in enumerate(legal_lines):
        d.text((42,550+i*28),line,font=font(spec.font,24),fill="#3D493D")
    return layer


def offset(index: int, count: int) -> int:
    if index<9:
        p=index/9
        # Small, deterministic overshoot; text becomes readable only at rest.
        ease=1+1.3*(p-1)**3+0.3*(p-1)**2
        return round((1-ease)*1100)
    if index>=count-12:
        return round(((index-(count-12))/11)**3*1100)
    return 0


def composite(base: Image.Image, spec: AdSpec, index: int, prepared=None):
    out=base.convert("RGBA")
    x,y,_,_=spec.box
    shift=offset(index,spec.frames)
    out.alpha_composite(prepared if prepared is not None else panel(spec),(x,y+shift))
    return out.convert("RGB")


def draft_label(image: Image.Image, font_path: str):
    out=image.copy(); d=ImageDraw.Draw(out)
    d.rounded_rectangle((80,151,1000,240),radius=14,fill="#17251D")
    face=font(font_path,30)
    for y,text in ((162,"ЧЕРНОВИК"),(199,"НЕ ДЛЯ ПУБЛИКАЦИИ")):
        x=(1080-face.getlength(text))/2
        d.text((x,y),text,font=face,fill="#F5F3EA")
    return out
