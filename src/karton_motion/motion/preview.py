import time
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageFilter
from ..config import Config
from ..util import read_json, atomic_json, digest
from ..render.encode import encode_frames
from .director import direct
from .renderer import composite, panel, draft_label


def motion_preview(config: Config, seconds: float, variant="motion"):
    start=time.perf_counter()
    audit=read_json(config.work_dir/"local/visual_sample.json")
    if abs(audit["source_time"]-seconds)>0.01:
        raise ValueError("Для этой source-time нет проверенной фоновой области; сначала выполните локальный visual_sample")
    x,y,w,h=audit["analysis"]["safe_background_region"]
    if min(x,y,w,h)<0 or w*h<0.01 or x+w>1.0001 or y+h>1.0001:
        raise ValueError("Некорректная фоновая область")
    cap=cv2.VideoCapture(str(config.source));cap.set(cv2.CAP_PROP_POS_MSEC,seconds*1000)
    ok,bgr=cap.read();cap.release()
    if not ok:raise ValueError("Кадр не прочитан")
    height,width=bgr.shape[:2]
    # Use an identified empty background crop, excluding monitor/account text.
    crop=bgr[round(y*height):round((y+h)*height),round(x*width):round((x+w)*width)]
    background=Image.fromarray(cv2.cvtColor(crop,cv2.COLOR_BGR2RGB)).resize((1080,1920),Image.Resampling.LANCZOS)
    background=background.filter(ImageFilter.GaussianBlur(8))
    background=Image.blend(background,Image.new("RGB",background.size,"#243B2E"),0.55)
    spec=direct(config)
    prepared=panel(spec)
    output=config.work_dir/"previews"/variant
    output.mkdir(parents=True,exist_ok=True)
    def frames():
        for i in range(spec.frames):
            rendered=draft_label(composite(background,spec,i,prepared),str(config.font_bold))
            if i in (4,45,128):
                rendered.save(output/f"frame-{i:03d}.jpg",quality=95)
            yield rendered
    from ..music.mix import sound_design
    sound_design(output/"sound.wav",spec.frames/30,config.seed)
    encode_frames(frames(),output/"motion.mp4",spec.frames,output/"sound.wav")
    atomic_json(output/"adspec.json",spec.model_dump())
    atomic_json(output/"report.json",{"status":"draft", "publish_ready":False,"source_sha256":digest(config.source),
                 "source_time":seconds,"background_roi":[x,y,w,h],"privacy_method":"empty background crop; sampled local VLM assessment",
                 "duration_sec":spec.frames/30,"elapsed_sec":round(time.perf_counter()-start,3),
                 "review_required":["whole motion playback by user", "official brand assets missing"],
                 "full_video_watched_by_assistant":False})
    (output/"index.html").write_text('''<!doctype html><html lang="ru"><meta charset="utf-8"><title>Картон · Motion preview</title>
<style>body{margin:40px;background:#112118;color:#f5f3ea;font:18px Arial}video{height:78vh;border-radius:20px}a{color:#d5ef51}main{display:flex;gap:40px;align-items:center}h1{font-size:48px}p{max-width:480px;line-height:1.5}</style>
<main><video src="motion.mp4" controls loop playsinline></video><div><h1>Картон</h1><p>Рекламная вставка · 4,5 секунды · 1080×1920</p>
<p>Въезд 0,3 с, спокойная фаза чтения, плавный выход. Временный текстовый знак. Черновик для просмотра.</p>
<p><a href="adspec.json">Спецификация</a> · <a href="report.json">Отчёт</a></p></div></main></html>''',encoding="utf-8")
    return {"preview":str(output/"motion.mp4")}
