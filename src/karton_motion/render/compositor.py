from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from PIL import Image,ImageDraw
from ..captions.layout import groups,draw_captions,srt
from ..framing.privacy import load_masks,apply_masks
from ..framing.composition import compose
from ..motion.director import direct
from ..motion.renderer import panel,composite,draft_label,font,wrap
from ..music.mix import mix_audio
from ..util import read_json,atomic_json,digest,log
from ..privacy.text import redact,redact_tree
from .timeline import Timeline
from .encode import encode_frames


def decoded_frames(source,clip,width,height):
    count=clip.output_end-clip.output_start
    filters=f"setpts=(PTS-STARTPTS)/{clip.speed},fps=30:start_time=0"
    command=["ffmpeg","-v","error","-protocol_whitelist","file,pipe,crypto,data","-ss",str(clip.source_start),
             "-i",str(source),"-an","-vf",filters,"-frames:v",str(count),"-f","rawvideo","-pix_fmt","rgb24","pipe:1"]
    process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    size=width*height*3
    try:
        for i in range(count):
            data=process.stdout.read(size)
            if len(data)!=size:raise RuntimeError(f"Video decode ended at {i}/{count}")
            yield Image.frombytes("RGB",(width,height),data)
    finally:
        if process.poll() is None:process.kill()
        process.wait(timeout=20)


def text_banner(image,text,y,font_path,size=52):
    out=image.copy();draw=ImageDraw.Draw(out);face=font(font_path,size)
    lines=wrap(text,face,820)
    if len(lines)>2:raise ValueError("Хук/CTA не помещается в 2 строки")
    h=40+len(lines)*(size+13)
    draw.rounded_rectangle((80,y,1000,y+h),radius=22,fill="#17251D")
    for i,line in enumerate(lines):
        draw.text(((1080-face.getlength(line))/2,y+15+i*(size+13)),line,font=face,fill="#F5F3EA")
    return out


def render_reel(config,reel=1,production=False,variant=None,destination=None):
    start=time.perf_counter()
    analysis=read_json(config.work_dir/"local/analysis.json")
    plans=config.work_dir/f"local/plans/reel-{reel:02d}"
    timeline=Timeline.model_validate(read_json(plans/"timeline.json"))
    if timeline.selection_method!="legacy":
        return render_timeline(config,timeline,analysis,plans,reel,production,destination)
    if destination is not None:
        raise ValueError("Queued rendering requires a v2 timeline; rebuild the plan")
    if digest(config.source)!=timeline.source_sha256:
        raise ValueError("Исходник изменился, таймлайн устарел")
    masks=load_masks(config.masks_file,timeline.source_sha256)
    privacy_verified=all(masks.reviewed(c.source_start,c.source_end) for c in timeline.clips)
    if production and not privacy_verified:
        raise ValueError("Маски не проверены на всём интервале; доступен только локальный черновик")
    if production:
        errors=config.publication_errors()
        if errors:raise ValueError("; ".join(errors))
    name=f"reel-{reel:02d}"+("-"+variant if variant else "")
    output=config.work_dir/("out" if production else "previews/reels")/name
    output.mkdir(parents=True,exist_ok=True)
    transcript=analysis["transcript"]
    cue_groups=groups(transcript,timeline,masks.mute_intervals,str(config.font_bold))
    hooks=read_json(plans/"hooks.json")
    hook=hooks["variants"][hooks["selected"]]["text"]
    spec=direct(config)
    prepared=panel(spec)
    video=next(s for s in analysis["probe"]["streams"] if s["codec_type"]=="video")
    key=hashlib.sha256(json.dumps({"timeline":timeline.model_dump(),"masks":masks.model_dump(),
                       "music":config.music.model_dump(mode="json"),
                       "music_sha256":digest(config.music.track) if config.music.track and config.music.track.is_file() else None,
                       "version":"master-v2-aac-headroom"},sort_keys=True).encode()).hexdigest()
    cache=config.work_dir/"cache/masters"/key
    cache.mkdir(parents=True,exist_ok=True)
    master=cache/"master.mp4"
    cache_hit=False
    if (cache/"manifest.json").is_file() and master.is_file():
        manifest=read_json(cache/"manifest.json")
        cache_hit=manifest.get("status")=="complete" and manifest.get("sha256")==digest(master)
    if not cache_hit:
        audio,audio_report=mix_audio(config,timeline,masks,transcript,cache)
        def clean_frames():
            for clip in timeline.clips:
                for i,image in enumerate(decoded_frames(config.source,clip,video["width"],video["height"])):
                    seconds=clip.source_start+i/30*clip.speed
                    yield compose(apply_masks(image,seconds,masks),clip.layout)
        encode_frames(clean_frames(),master,timeline.total_frames,audio,config.export.crf)
        atomic_json(cache/"manifest.json",{"status":"complete","sha256":digest(master)})
    audio_report=read_json(cache/"audio_report.json")
    from .timeline import Clip
    master_clip=Clip(source_start=0,source_end=timeline.total_frames/30,output_start=0,output_end=timeline.total_frames,layout="vertical")
    def frames():
        for i,image in enumerate(decoded_frames(master,master_clip,1080,1920)):
            ad=next((s for s in timeline.slots if s.kind=="ad" and s.start<=i<s.end),None)
            cta=next((s for s in timeline.slots if s.kind=="cta" and s.start<=i<s.end),None)
            if i<90:image=text_banner(image,hook,290,str(config.font_bold))
            if ad:image=composite(image,spec,i-ad.start,prepared)
            if cta:image=text_banner(image,config.campaign.cta,1150,str(config.font_bold),60)
            image=draw_captions(image,cue_groups,i,str(config.font_bold),spec.box if ad else None)
            if not production:image=draft_label(image,str(config.font_bold))
            if i==45:image.save(output/"cover.jpg",quality=95)
            yield image
    encode_frames(frames(),output/"video.mp4",timeline.total_frames,cache/"mix.wav",config.export.crf)
    # Master has the exact same masks. Kept locally, reusable when the campaign changes.
    shutil.copy2(master,output/"master.mp4")
    for name in ("timeline.json","hooks.json","scenes.json","storyboard.md"):
        shutil.copy2(plans/name,output/name)
    atomic_json(output/"masks.json",masks.model_dump())
    atomic_json(output/"adspec.json",spec.model_dump())
    atomic_json(output/"captions.json",cue_groups)
    (output/"captions.srt").write_text(srt(cue_groups),encoding="utf-8")
    report={"status":"rendered_for_review","publish_ready":False,"draft":not production,
            "variant_of":f"reel-{reel:02d}" if variant else None,
            "versions":{"software":"karton-motion-studio 0.1.0",
                        "asr":transcript["backend"],"asr_revision":transcript["model_revision"],
                        "asr_device":transcript["device"]},
            "source_sha256":timeline.source_sha256,"source_intervals":[[c.source_start,c.source_end] for c in timeline.clips],
            "duration_sec":timeline.total_frames/30,"fps":30,"audio":audio_report,"master_cache_hit":cache_hit,
            "elapsed_sec":round(time.perf_counter()-start,3),"privacy_reviewed":privacy_verified,
            "full_playback_reviewed":False,"manual_review_reasons":["full playback and speech alignment", "mask tracking across every frame", "temporary brand assets"],
            "low_confidence_word_count":sum(1 for c in timeline.clips for s in transcript["segments"] for w in s["words"] if c.source_start<=w["start"]<c.source_end and w.get("probability",0)<.45)}
    atomic_json(output/"render_report.json",report)
    (output/"index.html").write_text('''<!doctype html><html lang="ru"><meta charset="utf-8"><title>Картон · Рилс</title>
<style>body{background:#17251d;color:#f5f3ea;font:18px Arial;padding:30px}video{height:82vh}a{color:#d5ef51}p{line-height:1.5}</style>
<h1>Картон · монтажная проба</h1><video controls src="video.mp4" poster="cover.jpg"></video>
<p><a href="storyboard.md">Раскадровка</a> · <a href="render_report.json">Отчёт</a> · <a href="timeline.json">Таймлайн</a></p>
<p>Проверьте весь ролик, речь и непрозрачные маски, затем исправьте карту масок локально.</p></html>''',encoding="utf-8")
    log("render","complete",elapsed_sec=report["elapsed_sec"],master_cache="hit" if cache_hit else "miss")
    return report


def render_timeline(config,timeline,analysis,plans,reel=1,production=False,destination=None):
    """One frame generator for previews and final encodes of timeline v2."""
    from ..performance import ResourceMonitor
    from ..framing.privacy import Masks
    from ..captions.layout import draw_timeline_captions,export_srt
    from .design import compose_timeline,draw_overlays
    from ..storage.cache import Cache
    from ..music.mix import audio_cache_key
    if len(timeline.sources)!=1 or any(clip.source_id!=timeline.sources[0].id for clip in timeline.clips):
        raise ValueError("This renderer requires one source per job; multi-source assembly is not enabled")
    if digest(config.source)!=timeline.source_sha256:
        raise ValueError("Source changed since planning")
    if config.privacy.redact_text and redact_tree(timeline.model_dump(mode="json"))!=timeline.model_dump(mode="json"):
        raise ValueError("Timeline contains unredacted private identifiers; rebuild the plan")
    settings={"timeline":timeline.model_copy(update={"input_fingerprint":""}).model_dump(mode="json"),
              "music":config.music.model_dump(mode="json"),"subtitle_sync":analysis.get("sync_reports",[])}
    expected=hashlib.sha256(json.dumps(settings,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if expected!=timeline.input_fingerprint:
        raise ValueError("Render settings changed since planning; run plan again")
    for name,path in (("font-regular",config.font),("font-bold",config.font_bold)):
        asset=next((item for item in timeline.assets if item.id==name),None)
        if asset is None or digest(path)!=asset.sha256:
            raise ValueError("Font differs from the timeline asset")
    if production:
        errors=config.publication_errors()
        if errors:raise ValueError("; ".join(errors))
        reviewed_masks=load_masks(config.masks_file,timeline.source_sha256) if config.masks_file else None
        if reviewed_masks is None or not all(reviewed_masks.reviewed(clip.source_start,clip.source_end) for clip in timeline.clips):
            raise ValueError("Privacy has not been reviewed for this output")
        if reviewed_masks.tracks!=timeline.masks or [tuple(pair) for pair in reviewed_masks.mute_intervals]!=timeline.mute_intervals:
            raise ValueError("Privacy annotations changed since planning; rebuild the timeline")
    masks=Masks(source_sha256=timeline.source_sha256,tracks=timeline.masks,mute_intervals=timeline.mute_intervals)
    output=destination if destination is not None else config.work_dir/("out" if production else "previews/reels")/f"reel-{reel:02d}"
    output.mkdir(parents=True,exist_ok=True)
    video=next(stream for stream in analysis["probe"]["streams"] if stream["codec_type"]=="video")
    cache=config.cache_root/"audio"/audio_cache_key(config,timeline,analysis["transcript"])
    cached=False
    if (cache/"manifest.json").is_file() and (cache/"mix.wav").is_file():
        manifest=read_json(cache/"manifest.json")
        cached=manifest.get("sha256")==digest(cache/"mix.wav") and (cache/"audio_report.json").is_file()
    with ResourceMonitor(stage="render",report=output/"performance.json") as meter:
        if not cached:
            audio,audio_report=mix_audio(config,timeline,masks,analysis["transcript"],cache)
            atomic_json(cache/"manifest.json",{"status":"complete","sha256":digest(audio)})
        else:
            audio=cache/"mix.wav";audio_report=read_json(cache/"audio_report.json")
        ad_spec=direct(config) if timeline.ads_enabled else None
        ad_panel=panel(ad_spec) if ad_spec else None
        checkpoints={0,15,45,89,90,timeline.total_frames-90,timeline.total_frames-1}
        checkpoints.update(clip.output_start for clip in timeline.clips)
        sample_dir=output/"frames";sample_dir.mkdir(exist_ok=True)
        def frames():
            from ..jobs.progress import report as progress
            batch_index=int(os.environ.get("KARTON_RENDER_INDEX","0"))
            batch_count=int(os.environ.get("KARTON_RENDER_COUNT","1"))
            for clip in timeline.clips:
                for offset,raw in enumerate(decoded_frames(config.source,clip,video["width"],video["height"])):
                    index=clip.output_start+offset
                    seconds=clip.source_start+offset/30*clip.speed
                    image=compose_timeline(apply_masks(raw,seconds,masks),clip,index,timeline.style)
                    image=draw_overlays(image,timeline,index,str(config.font),str(config.font_bold))
                    image=draw_timeline_captions(image,timeline.captions,index,str(config.font_bold),timeline.style)
                    if ad_spec:
                        ad=next((slot for slot in timeline.slots if slot.kind=="ad" and slot.start<=index<slot.end),None)
                        if ad:image=composite(image,ad_spec,index-ad.start,ad_panel)
                    if index==45:
                        image.save(output/"cover.jpg",quality=95)
                    if index in checkpoints:
                        image.save(sample_dir/f"frame-{index:04d}.jpg",quality=92)
                    if index%30==0:
                        progress(config.work_dir,"render",(batch_index+index/timeline.total_frames)/batch_count,
                                 frame=index,total_frames=timeline.total_frames,reel=reel)
                    yield image
        encode_frames(frames(),output/"video.mp4",timeline.total_frames,audio,timeline.style.crf)
    for name in ("timeline.json","hooks.json","scenes.json","storyboard.md","provenance.json","source.json","framing.json","candidate.json","subtitle_sync.json","privacy.json","privacy-performance.json","masks.json"):
        if (plans/name).is_file():shutil.copy2(plans/name,output/name)
    atomic_json(output/"captions.json",[cue.model_dump() for cue in timeline.captions])
    (output/"captions.srt").write_text(export_srt(timeline.captions),encoding="utf-8")
    credit=config.rights.attribution+"\n"+config.rights.evidence_url+"\n"
    (output/"ATTRIBUTION.txt").write_text(redact(credit) if config.privacy.redact_text else credit,encoding="utf-8")
    report={"status":"rendered_for_review","draft":not production,"publish_ready":False,
            "source_sha256":timeline.source_sha256,"video_sha256":digest(output/"video.mp4"),
            "timeline_sha256":digest(plans/"timeline.json"),"duration_sec":timeline.total_frames/30,
            "total_frames":timeline.total_frames,"fps":30,"selection_method":timeline.selection_method,
            "audio":audio_report,"audio_cache_hit":cached,"performance":meter.result,
            "privacy_reviewed":False,"full_playback_reviewed":False,"listening_reviewed":False,
            "manual_review_reasons":timeline.review_reasons,
            "advertising_enabled":timeline.ads_enabled,
            "privacy":read_json(plans/"privacy.json") if (plans/"privacy.json").is_file() else {"status":"not_scanned"},
            "subtitle_sync":read_json(plans/"subtitle_sync.json") if (plans/"subtitle_sync.json").is_file() else analysis.get("sync_reports",[])}
    atomic_json(output/"render_report.json",report)
    (output/"index.html").write_text('''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Монтажная студия · Предпросмотр</title><style>body{margin:0;background:#101115;color:#f4f4f8;font:16px system-ui;display:flex;gap:40px;justify-content:center;padding:32px;flex-wrap:wrap}video{height:86vh;max-width:100%;border-radius:18px}main{max-width:460px;padding-top:30px}h1{font-size:32px;letter-spacing:-1px}a{color:#d7f75b}p{line-height:1.6}.tag{color:#989ba8;font-size:13px}ul{padding-left:20px;line-height:2.2}</style>
<video controls preload="metadata" src="video.mp4" poster="cover.jpg"></video><main><p class="tag">ЛОКАЛЬНАЯ МОНТАЖНАЯ СТУДИЯ</p><h1>Один законченный эпизод.</h1><p>Проверьте начало, развязку, кадрирование, субтитры и звук. Публичная отправка отключена.</p><ul><li><a href="video.mp4">MP4</a></li><li><a href="cover.jpg">Обложка</a></li><li><a href="storyboard.md">Монтажный план</a></li><li><a href="hooks.json">Три хука</a></li><li><a href="render_report.json">Отчёт рендера</a></li><li><a href="qa_report.json">Проверка качества</a></li><li><a href="ATTRIBUTION.txt">Авторство исходника</a></li></ul></main></html>''',encoding="utf-8")
    log("render","complete",elapsed_sec=meter.result["elapsed_sec"],frames=timeline.total_frames,output=str(output/"video.mp4"))
    return report
