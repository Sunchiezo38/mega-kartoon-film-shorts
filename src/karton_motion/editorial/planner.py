from __future__ import annotations

import base64
import io
import json
import time
from pathlib import Path
from typing import Literal
import cv2
from PIL import Image,ImageDraw,ImageFont
from pydantic import Field, model_validator
from ..analysis.local_models import Ollama,transcribe,detect_scenes
from ..config import Config,Strict
from ..ingest.probe import probe
from ..storage.cache import Cache
from ..util import atomic_json,read_json,digest,log
from ..render.timeline import Clip,Timeline,frame,slots


class Hook(Strict):
    text: str
    first_three_seconds: str
    evidence_source_start: float
    evidence_source_end: float


class Candidate(Strict):
    source_start: float = Field(ge=0)
    source_end: float = Field(gt=0)
    topic: str
    summary: str
    beginning: str
    development: str
    resolution: str
    evidence: str
    interest: float = Field(ge=0,le=1)
    completeness: float = Field(ge=0,le=1)
    visual_quality: float = Field(ge=0,le=1)
    audio_quality: float = Field(ge=0,le=1)
    confidence: float = Field(ge=0,le=1)
    duplicate_penalty: float = Field(ge=0,le=1)
    incomplete_phrase_penalty: float = Field(ge=0,le=1)
    hooks: list[Hook] = Field(min_length=3,max_length=3)
    selected_hook: int = Field(ge=0,le=2)
    mood: Literal["calm","tension","battle","triumph","sad","epic-town"]
    bpm: int = Field(ge=40,le=200)
    intensity: float = Field(ge=0,le=1)

    @model_validator(mode="after")
    def valid(self):
        if not 22.5<=self.source_end-self.source_start<=45:
            raise ValueError("Кандидат должен длиться 22,5–45 с")
        return self


class Selection(Strict):
    summary: str
    reviewed_sample_times: list[float]
    test_interval_start: float
    test_interval_end: float
    candidates: list[Candidate]
    rejection_reasons: list[str]
    private_speech_intervals: list[list[float]]


def overview(config: Config,duration):
    cap=cv2.VideoCapture(str(config.source))
    times=[float(x) for x in range(0,int(duration),10)]
    sheet=Image.new("RGB",(180*6,352*((len(times)+5)//6)),"#17251d")
    face=ImageFont.truetype(str(config.font_bold),20)
    for i,seconds in enumerate(times):
        cap.set(cv2.CAP_PROP_POS_MSEC,seconds*1000)
        ok,bgr=cap.read()
        if not ok:continue
        im=Image.fromarray(cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB))
        im.thumbnail((180,320))
        x=(i%6)*180;y=(i//6)*352
        sheet.paste(im,(x,y+36))
        ImageDraw.Draw(sheet).text((x+8,y+3),f"{seconds:.0f} s",font=face,fill="white")
    cap.release()
    buf=io.BytesIO();sheet.save(buf,format="JPEG",quality=85)
    return base64.b64encode(buf.getvalue()).decode(),times


def analyze(config: Config):
    metadata=probe(config.source,timestamps=False)
    source_hash=metadata["source_sha256"]
    transcript=transcribe(config,source_hash)
    shots=detect_scenes(config,source_hash)
    image,times=overview(config,float(metadata["format"]["duration"]))
    cache=Cache(config.work_dir/"cache")
    model=Ollama(config)
    tags=model.request("tags")["models"]
    model_digest=next((x["digest"] for x in tags if x["name"]==config.models.ollama_model),"unknown")
    key=cache.key("editorial",source_hash,{"model_digest":model_digest,"seed":config.seed,
                  "source_transcript":transcript["model_revision"],"profile":config.content_profile},"selection-v2")
    stored=cache.get("editorial",key)
    if config.editorial_file and config.editorial_file.is_file():
        manual=Selection.model_validate(read_json(config.editorial_file))
        stored={"selection":manual.model_dump(),"metrics":{"backend":"manual provisional annotation"},
                "model_digest":model_digest,"needs_editorial_review":True}
    if stored is None:
        speech=[{"start":s["start"],"end":s["end"],"text":s["text"]} for s in transcript["segments"]]
        allowed=[(a["start"],b["end"]) for a in speech for b in speech if 25<=b["end"]-a["start"]<=35]
        prompt=("Пиши КРАТКО, до 1500 токенов. Посмотри выборочную раскадровку и полный локальный ASR ниже. Это НЕ полный просмотр видео. "
                "Выбери только законченные истории из ОДНОГО непрерывного интервала примерно 25–35 секунд "
                "(допустимо 22.5–45), без обрезанных фраз. Для каждой ровно 3 честных хука с таймкодами доказательства. "
                "Для немых сцен опиши видимое, не придумывай речь или успешную оплату. Никаких личных реквизитов, "
                "балансов или сумм личных операций в ответе. Интервалы произнесения таких сведений вынеси в "
                "private_speech_intervals для заглушения. Не обещай текущие условия сервиса. "
                "Требуется ровно ОДНА лучшая история для первого демо. Если истории нет, candidates=[]. "
                "Все кандидаты должны находиться внутри одного тестового 120-секундного отрезка source, "
                "укажи test_interval_start/end. Объясни отклонение других историй. "
                "Интерес и цельность оценивай по смыслу, не по громкости. Mood при неуверенности calm. "
                f"Длительность исходника {metadata['format']['duration']}. Времена кадров {times}. "
                f"ОБЯЗАТЕЛЬНО выбери source_start и source_end точно из одной пары: {allowed}. "
                "ASR="+json.dumps(speech,ensure_ascii=False))
        raw,metrics=model.generate(prompt,[image],Selection.model_json_schema())
        atomic_json(config.work_dir/"local/selection-proposal.json",raw)
        selection=Selection.model_validate(raw)
        stored={"selection":selection.model_dump(),"metrics":metrics,"model_digest":model_digest}
        cache.put("editorial",key,stored)
        log("editorial","complete",cache="miss",**metrics)
    else:
        log("editorial","complete",cache="manual" if stored.get("needs_editorial_review") else "hit")
    analysis={"source_sha256":source_hash,"probe":metadata,"transcript":transcript,
              "camera_shots":shots,**stored,"review_mode":"sampled local VLM + full ASR; not full playback"}
    atomic_json(config.work_dir/"local/analysis.json",analysis)
    return analysis


def make_plans(config: Config):
    analysis=read_json(config.work_dir/"local/analysis.json")
    if digest(config.source)!=analysis["source_sha256"]:
        raise ValueError("Исходник изменился: повторите analyze")
    raw=read_json(config.editorial_file) if config.editorial_file and config.editorial_file.exists() else analysis["selection"]
    selection=Selection.model_validate(raw)
    source_duration=float(analysis["probe"]["format"]["duration"])
    if abs(selection.test_interval_end-selection.test_interval_start-120)>0.1 or not 0<=selection.test_interval_start<selection.test_interval_end<=source_duration:
        raise ValueError("Нужен корректный 120-секундный тестовый интервал")
    accepted=[]; rejected=list(selection.rejection_reasons)
    for candidate in sorted(selection.candidates,key=lambda c:c.interest+c.completeness-c.duplicate_penalty,reverse=True):
        if not selection.test_interval_start<=candidate.source_start<candidate.source_end<=selection.test_interval_end:
            rejected.append("Кандидат вне тестового интервала");continue
        if any(max(0,min(c.source_end,candidate.source_end)-max(c.source_start,candidate.source_start))>0.4*(candidate.source_end-candidate.source_start) for c in accepted):
            rejected.append("Перекрывающийся кандидат — вариант, не отдельная история");continue
        if candidate.completeness<0.6 or candidate.incomplete_phrase_penalty>0.5:
            rejected.append("Недостаточно законченная история");continue
        accepted.append(candidate)
        if len(accepted)>=config.export.count:break
    if not accepted:
        raise ValueError("Нет цельных кандидатов: нужна ручная разметка local/editorial.json")
    plans=[]
    for n,c in enumerate(accepted,1):
        count=frame(c.source_end-c.source_start)
        video=next(s for s in analysis["probe"]["streams"] if s["codec_type"]=="video")
        layout="vertical" if abs(video["width"]/video["height"]-9/16)<0.03 else "fit"
        tl=Timeline(total_frames=count,source_sha256=analysis["source_sha256"],
                    clips=[Clip(source_start=c.source_start,source_end=c.source_end,output_start=0,output_end=count,layout=layout)],
                    slots=slots(config,count))
        target=config.work_dir/f"local/plans/reel-{n:02d}"
        atomic_json(target/"timeline.json",tl.model_dump())
        atomic_json(target/"hooks.json",{"variants":[h.model_dump() for h in c.hooks],"selected":c.selected_hook})
        atomic_json(target/"candidate.json",c.model_dump())
        atomic_json(target/"scenes.json",[{"scene_id":"story-1","source_intervals":[[c.source_start,c.source_end]],
                    "output_start":0,"duration_sec":count/30,"mood":c.mood if c.confidence>=0.65 else "calm",
                    "bpm":c.bpm,"measured_bpm":None,"intensity":c.intensity,"confidence":c.confidence,"evidence":c.evidence}])
        hooks="\n".join(f"{i+1}. {h.text} — {h.first_three_seconds}" for i,h in enumerate(c.hooks))
        ads="; ".join(f"{s.kind} {s.start/30:.2f}–{s.end/30:.2f}" for s in tl.slots)
        (target/"storyboard.md").write_text(f"# {c.topic}\n\n{hooks}\n\nВыбран: {c.selected_hook+1}.\n\n"
            f"Источник {c.source_start:.2f}–{c.source_end:.2f} → output 0–{count/30:.2f} с.\n\n"
            f"Начало: {c.beginning}\n\nРазвитие: {c.development}\n\nРазвязка: {c.resolution}\n\n"
            f"Речь: исходная, по словным таймкодам ASR; личные сведения заглушить.\n\n"
            f"Текст: выбранный хук 0–3 с, субтитры до двух строк; {ads}.\n\n"
            f"B-roll: только предоставленный исходник. Дополнительный материал не добавлен.\n\n"
            f"Звук: исходный, нормализация, музыка согласно конфигу.\n\n"
            f"Ассеты: исходное видео, шрифт с кириллицей, временный текстовый знак «Картон».\n\n"
            f"ТЗ: проверить каждую маску на движении, смысл и слова ASR, первую и последнюю реплики.\n",
            encoding="utf-8")
        plans.append({"reel":n,"source_interval":[c.source_start,c.source_end],"duration":count/30,"topic":c.topic})
    result={"plans":plans,"rejected":rejected,"test_interval":[selection.test_interval_start,selection.test_interval_end]}
    atomic_json(config.work_dir/"local/plan_report.json",result)
    log("plan","complete",reels=len(plans),rejected=len(rejected))
    return result
