"""Deterministic video composition; reads geometry and timing from the timeline."""
from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
import numpy as np
from PIL import Image,ImageDraw,ImageFilter
from ..motion.renderer import font
from ..captions.layout import balanced_lines


def crop_at(clip,index):
    if not clip.crop:
        return .5,.5,1
    points=clip.crop
    times=[point.frame for point in points]
    position=min(max(0,bisect_right(times,index)-1),len(points)-2)
    a,b=points[position:position+2]
    t=max(0,min(1,(index-a.frame)/(b.frame-a.frame)))
    return tuple(getattr(a,name)+(getattr(b,name)-getattr(a,name))*t for name in ("center_x","center_y","width"))


def secondary_at(clip,index):
    points=clip.crop
    position=min(max(0,bisect_right([point.frame for point in points],index)-1),len(points)-2)
    a,b=points[position:position+2]
    t=max(0,min(1,(index-a.frame)/(b.frame-a.frame)))
    if any(getattr(point,name) is None for point in (a,b) for name in ("secondary_x","secondary_y")):
        raise ValueError("Split composition requires two fully tracked subject centers")
    return tuple(getattr(a,name)+(getattr(b,name)-getattr(a,name))*t for name in ("secondary_x","secondary_y"))


def _window(image,center_x,center_y,width,target):
    source_w,source_h=image.size
    wanted_w=min(source_w,max(1,width*source_w))
    wanted_h=wanted_w*target[1]/target[0]
    if wanted_h>source_h:
        wanted_h=source_h;wanted_w=wanted_h*target[0]/target[1]
    x=max(0,min(source_w-wanted_w,center_x*source_w-wanted_w/2))
    y=max(0,min(source_h-wanted_h,center_y*source_h-wanted_h/2))
    return image.crop((round(x),round(y),round(x+wanted_w),round(y+wanted_h))).resize(target,Image.Resampling.LANCZOS)


def compose_timeline(image,clip,index,style):
    center_x,center_y,width=crop_at(clip,index)
    if clip.layout=="vertical":
        return image.resize((1080,1920),Image.Resampling.LANCZOS)
    if clip.layout=="crop":
        return _window(image,center_x,center_y,width,(1080,1920))
    # Blur at reduced resolution to avoid spending most render time on a background.
    background=image.resize((180,320),Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(12))
    background=Image.blend(background,Image.new("RGB",background.size,style.background),.83)
    canvas=background.resize((1080,1920),Image.Resampling.BILINEAR)
    if clip.layout=="cinema":
        foreground=_window(image,center_x,center_y,width,(1080,1240))
        canvas.paste(foreground,(0,340))
    elif clip.layout=="split":
        second_x,second_y=secondary_at(clip,index)
        canvas.paste(_window(image,center_x,center_y,width,(1080,600)),(0,340))
        canvas.paste(_window(image,second_x,second_y,width,(1080,600)),(0,980))
        draw=ImageDraw.Draw(canvas)
        draw.line((72,959,1008,959),fill="#41454B",width=2)
    else:
        foreground=image.copy();foreground.thumbnail((1080,1240),Image.Resampling.LANCZOS)
        canvas.paste(foreground,((1080-foreground.width)//2,(1920-foreground.height)//2))
    return canvas


@lru_cache(maxsize=1)
def edge_shade():
    alpha=np.zeros((1920,1080),dtype=np.uint8)
    alpha[:370]=np.linspace(210,0,370,dtype=np.uint8)[:,None]
    alpha[1460:]=np.linspace(0,160,460,dtype=np.uint8)[:,None]
    layer=Image.new("RGBA",(1080,1920),(0,0,0,0))
    layer.putalpha(Image.fromarray(alpha))
    return layer


def draw_overlays(image,timeline,index,font_path,bold_path):
    canvas=Image.alpha_composite(image.convert("RGBA"),edge_shade())
    draw=ImageDraw.Draw(canvas)
    small=font(bold_path,25)
    title=timeline.style.title.upper()
    if title:
        draw.rounded_rectangle((72,158,78,184),radius=3,fill=timeline.style.accent)
        draw.text((96,154),title,font=small,fill="#D4D5DA")
    for overlay in timeline.overlays:
        if not overlay.start<=index<overlay.end:
            continue
        if overlay.kind=="attribution":
            credit=font(font_path,19)
            lines=balanced_lines(overlay.text,credit,930)
            for line_index,line in enumerate(lines):
                draw.text(((1080-credit.getlength(line))/2,1644+line_index*23),line,font=credit,fill="#B9BBC4")
            continue
        if overlay.kind not in ("hook","cta"):
            continue
        face=font(bold_path,55 if overlay.kind=="hook" else 49)
        lines=balanced_lines(overlay.text,face,925)
        age=index-overlay.start
        remaining=overlay.end-index
        opacity=min(1,age/7,remaining/6) if overlay.animation!="none" else 1
        rise=round(18*(1-min(1,age/9))**3) if overlay.animation=="rise" else 0
        layer=Image.new("RGBA",canvas.size,(0,0,0,0));ld=ImageDraw.Draw(layer)
        for row,line in enumerate(lines):
            ld.text((72,205+row*64+rise),line,font=face,fill=(249,249,251,round(255*opacity)),
                    stroke_width=1,stroke_fill=(10,12,15,round(160*opacity)))
        canvas=Image.alpha_composite(canvas,layer);draw=ImageDraw.Draw(canvas)
    return canvas.convert("RGB")
