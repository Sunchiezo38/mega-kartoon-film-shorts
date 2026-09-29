"""Build a self-contained render timeline from validated local inputs."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from ..analysis.framing import build_clips
from ..analysis.local_models import transcribe
from ..analysis.subtitle_sync import verify_subtitles, translation_timing
from ..captions.layout import project_subtitles
from ..domain.media import AssetRef,AudioLayer,GainPoint,HookVariant,RenderStyle,SourceRef,TextOverlay
from ..framing.privacy import Masks,load_masks
from ..ingest.probe import probe
from ..ingest.subtitles import SubtitleDocument,read_subtitles
from ..performance import ResourceMonitor
from ..privacy.plan import plan_privacy
from ..privacy.text import redact,redact_tree
from ..render.timeline import Timeline,frame,slots
from ..storage.offline import OfflineGuard
from ..util import atomic_json,read_json,digest,log


def analyze(config):
    metadata=probe(config.source,timestamps=False)
    source_hash=metadata["source_sha256"]
    if config.rights.source_sha256 and config.rights.source_sha256!=source_hash:
        raise ValueError("Source differs from the file whose provenance was confirmed")
    intervals=[(episode.start,episode.end) for episode in config.editing.episodes] if config.editing.mode=="manual" else []
    duration=float(metadata["format"]["duration"])
    if any(not 0<=a<b<=duration for a,b in intervals):
        raise ValueError("An episode exceeds source duration")
    subtitle=None;reference=None
    if config.subtitles.file:
        subtitle=read_subtitles(config.subtitles.file,language=config.subtitles.language,
                                encoding=config.subtitles.encoding,offset_seconds=config.subtitles.offset_seconds)
        reference=read_subtitles(config.subtitles.reference_file,language=config.models.language,
                                offset_seconds=config.subtitles.offset_seconds) if config.subtitles.reference_file else subtitle
    with ResourceMonitor(stage="analysis",report=config.work_dir/"local/analysis-performance.json") as meter, OfflineGuard() as guard:
        if any(stream["codec_type"]=="audio" for stream in metadata["streams"]):
            transcript=transcribe(config,source_hash,intervals or None)
        else:
            transcript={"segments":[],"backend":"no-audio-stream","language":None,"fallbacks":[]}
    sync=[]
    for start,end in intervals:
        if reference is not None and config.subtitles.verify_sync:
            report=verify_subtitles(reference,transcript,start,end)
            if subtitle.sha256!=reference.sha256:
                report["translation_timing"]=translation_timing(reference,subtitle,start,end)
                report["passed"]=report["passed"] and report["translation_timing"]["passed"]
            report["source_interval"]=[start,end]
            sync.append(report)
    result={"schema_version":2,"source_sha256":source_hash,"probe":metadata,"transcript":transcript,
            "subtitle_document":subtitle.model_dump() if subtitle else None,
            "reference_document":reference.model_dump() if reference else None,
            "sync_reports":sync,"performance":meter.result,"nonlocal_connection_attempts":len(guard.blocked),
            "selection_method":config.editing.mode}
    atomic_json(config.work_dir/"local/analysis.json",result)
    if config.mode=="film" and config.subtitles.verify_sync and any(not report["passed"] for report in sync):
        raise ValueError("Film subtitle synchronization failed; see local/analysis.json. Rendering was not started.")
    log("analysis","complete",source_duration=duration,subtitle_cues=len(subtitle.cues) if subtitle else 0,
        sync_pass=all(report["passed"] for report in sync),elapsed_sec=meter.result["elapsed_sec"])
    return result


def _assets(config):
    result=[]
    for name,path in (("font-regular",config.font),("font-bold",config.font_bold)):
        if not path.is_file():
            raise ValueError("Configured font file is missing")
        result.append(AssetRef(id=name,kind="font",filename=path.name,sha256=digest(path),
                               license_reference="Local system font; binary not redistributed"))
    if config.subtitles.file:
        result.append(AssetRef(id="subtitles",kind="subtitle",filename=config.subtitles.file.name,sha256=digest(config.subtitles.file)))
    return result


def make_plans(config):
    analysis=read_json(config.work_dir/"local/analysis.json")
    source_hash=digest(config.source)
    if analysis["source_sha256"]!=source_hash:
        raise ValueError("Source changed: analyze it again before planning")
    if config.mode=="film" and config.subtitles.verify_sync and any(not report["passed"] for report in analysis.get("sync_reports",[])):
        raise ValueError("Cannot plan a film with failed subtitle synchronization")
    document=SubtitleDocument.model_validate(analysis["subtitle_document"]) if analysis.get("subtitle_document") else None
    if document and document.sha256!=digest(config.subtitles.file):
        raise ValueError("Subtitles changed: analyze them again")
    episodes=config.editing.episodes
    selection_report=None
    if config.editing.mode=="automatic":
        from .selection import select
        episodes,selection_report=select(config,analysis)
    if not episodes:
        raise ValueError("No selected episodes are available")
    video=next(stream for stream in analysis["probe"]["streams"] if stream["codec_type"]=="video")
    time_base=Fraction(video["time_base"])
    source=SourceRef(sha256=source_hash,time_base_num=time_base.numerator,time_base_den=time_base.denominator,
                      duration_ticks=round(Fraction(video["duration"])/time_base),width=video["width"],height=video["height"],
                      title=config.rights.title,rights_reference=config.rights.evidence_url)
    manual_masks=load_masks(config.masks_file,source_hash) if config.masks_file else Masks(source_sha256=source_hash,tracks=[],
                    notes=["No mask annotations supplied; privacy review is still required"])
    plans=[]
    revision=None
    if config.editorial_file:
        from .revision import load_revision
        revision=load_revision(config.editorial_file,source_hash)
        if len(episodes)!=1:
            raise ValueError("An editorial revision must contain one output episode")
    for number,episode in enumerate(episodes[:config.export.count],1):
        total=frame(episode.end-episode.start)
        if config.export.strict_duration:
            if total!=frame(config.export.duration):
                raise ValueError("Episode does not fit strict duration; choose another interval without cutting its resolution")
        elif not frame(config.export.min_duration)<=total<=frame(config.export.max_duration):
            raise ValueError("Episode lies outside the configured duration budget")
        target=config.work_dir/f"local/plans/reel-{number:02d}"
        with ResourceMonitor(stage="framing",report=target/"framing-performance.json") as meter:
            if revision:
                if revision.total_frames!=total or min(c.source_start for c in revision.clips)<episode.start-1e-6 or max(c.source_end for c in revision.clips)>episode.end+1e-6:
                    raise ValueError("Editorial revision lies outside its declared episode")
                clips=revision.clips
                framing={"source":"editorial_revision","shots":len(clips),"cache_hit":False}
            else:
                clips,framing=build_clips(config,episode.start,episode.end,video,source_hash)
        masks,privacy_report=plan_privacy(config,analysis,episode,clips,manual_masks,target)
        if config.privacy.redact_text:
            episode=type(episode).model_validate(redact_tree(episode.model_dump()))
        hooks=[HookVariant(text=text,reason=episode.reason,source_start=episode.start,source_end=episode.end) for text in episode.hooks]
        overlays=[TextOverlay(kind="hook",text=episode.hooks[episode.selected_hook],start=0,end=90,animation="rise")]
        if config.editing.end_cta:
            overlays.append(TextOverlay(kind="cta",text=config.editing.end_cta,start=total-90,end=total,animation="fade"))
        if config.rights.attribution:
            overlays.append(TextOverlay(kind="attribution",text="Tears of Steel · Blender Foundation · CC BY 3.0" if config.rights.title=="Tears of Steel" else config.rights.attribution,
                                        start=0,end=total,animation="none"))
        timeline=Timeline(total_frames=total,source_sha256=source_hash,sources=[source],clips=clips,slots=slots(config,total),
                          style=RenderStyle(caption_size=config.subtitles.size,caption_max_lines=config.subtitles.max_lines,
                                            title=(config.rights.title or episode.title) if config.editing.mode=="automatic" else episode.title,
                                            crf=config.export.crf),
                          masks=masks.tracks,mute_intervals=masks.mute_intervals,assets=_assets(config),
                          audio=[AudioLayer(source_id="source-1",start=0,end=total,
                                            gain=[GainPoint(frame=0,db=-18),GainPoint(frame=3,db=0),
                                                  GainPoint(frame=total-6,db=0),GainPoint(frame=total,db=-24)])],
                          hooks=hooks,selected_hook=episode.selected_hook,selection_reason=episode.reason,
                          selection_method=config.editing.mode,overlays=overlays,seed=config.seed,ads_enabled=config.campaign.enabled,
                          review_reasons=["Manual episode selection" if config.editing.mode=="manual" else "Local semantic selection with sampled frames; human review is required",
                                          "Full visual playback and listening remain to be reviewed"])
        timeline.review_reasons.append("Automatic privacy detection and motion masks require review of the rendered version")
        if config.subtitles.enabled and document:
            timeline.captions=project_subtitles(document,timeline,str(config.font_bold),config.subtitles.size,
                                               config.subtitles.max_lines,masks.mute_intervals)
        elif config.subtitles.enabled:
            from ..captions.layout import groups
            from ..domain.media import Caption,Word
            cues=groups(analysis["transcript"],timeline,masks.mute_intervals,str(config.font_bold))
            timeline.captions=[Caption(start=cue["start"],end=cue["end"],text=" ".join(w["text"] for w in cue["words"]),
                                      words=[Word(**word) for word in cue["words"]],highlight="phrase",origin="asr") for cue in cues]
        if config.privacy.redact_text:
            timeline=Timeline.model_validate(redact_tree(timeline.model_dump(mode="json")))
        if revision:
            timeline=revision.model_copy(deep=True)
            timeline.masks=[*timeline.masks,*[track for track in masks.tracks if track not in timeline.masks]]
            from ..privacy.plan import merge_intervals
            timeline.mute_intervals=[tuple(pair) for pair in merge_intervals([*timeline.mute_intervals,*masks.mute_intervals])]
            # A private identifier typed into a caption also requires an audio
            # review/mute at the corresponding source interval before export.
            from ..privacy.text import find_private
            for cue in timeline.captions:
                if find_private(cue.text):
                    for clip in timeline.clips:
                        a,b=max(cue.start,clip.output_start),min(cue.end,clip.output_end)
                        if b>a:timeline.mute_intervals.append((clip.source_start+(a-clip.output_start)/30*clip.speed,
                                                             clip.source_start+(b-clip.output_start)/30*clip.speed))
            timeline=Timeline.model_validate(redact_tree(timeline.model_dump(mode="json")))
            hooks=timeline.hooks
            masks.tracks=timeline.masks
            masks.mute_intervals=[list(pair) for pair in timeline.mute_intervals]
            privacy_report["mask_tracks"]=len(masks.tracks)
            privacy_report["mute_intervals"]=masks.mute_intervals
            privacy_report["editorial_revision"]=True
            atomic_json(target/"privacy.json",redact_tree(privacy_report))
            atomic_json(target/"masks.json",masks.model_dump(mode="json"))
            atomic_json(target/"revision.json",{"base_timeline_sha256":read_json(config.editorial_file)["base_timeline_sha256"],"requires_new_review":True})
        fingerprint={"timeline":timeline.model_dump(mode="json"),"music":config.music.model_dump(mode="json"),
                     "subtitle_sync":analysis.get("sync_reports",[])}
        timeline.input_fingerprint=hashlib.sha256(json.dumps(fingerprint,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        atomic_json(target/"timeline.json",timeline.model_dump(mode="json"))
        atomic_json(target/"hooks.json",{"variants":[hook.model_dump() for hook in hooks],"selected":episode.selected_hook,
                                         "selection_reason":episode.reason,"method":config.editing.mode})
        if selection_report:
            candidate=selection_report["accepted"][number-1]
            atomic_json(target/"candidate.json",candidate)
            atomic_json(target/"subtitle_sync.json",candidate.get("subtitle_sync") or {})
        atomic_json(target/"framing.json",framing)
        atomic_json(target/"source.json",{"source_sha256":source_hash,"interval":[episode.start,episode.end],
                                          "title":config.rights.title,"attribution":config.rights.attribution})
        atomic_json(target/"provenance.json",config.rights.model_dump(mode="json"))
        scenes=[{"source":[clip.source_start,clip.source_end],"output_frames":[clip.output_start,clip.output_end],
                 "layout":clip.layout,"reason":clip.reason} for clip in clips]
        atomic_json(target/"scenes.json",scenes)
        method="ручной" if config.editing.mode=="manual" else "автоматический, локальная модель + проверка реплик и выборочных кадров"
        script=f"# {episode.title}\n\nОтбор: {method}.\n\n{episode.reason}\n\n"
        script+=f"Источник: {episode.start:.3f}–{episode.end:.3f} с. Выход: {total/30:.3f} с, 30 fps.\n\n"
        script+=f"Начало: {episode.beginning}\n\nРазвитие: {episode.development}\n\nРазвязка: {episode.resolution}\n\n"
        script+="## Хуки\n\n"+"\n".join(f"{index+1}. {text}" for index,text in enumerate(episode.hooks))
        script+=f"\n\nВыбран вариант {episode.selected_hook+1}; виден в кадрах [0, 90).\n\n## Монтаж\n\n"
        script+="\n".join(f"- [{clip.output_start}, {clip.output_end}) ← {clip.source_start:.3f}–{clip.source_end:.3f} с; {clip.layout}. {clip.reason}" for clip in clips)
        script+=f"\n\nОригинальный звук и музыка сохранены. Дополнительная музыка: {config.music.backend}.\n"
        script+=f"Субтитры: {len(timeline.captions)} фраз, без выдуманной точности времени слов.\n\n{config.rights.attribution}\n"
        script+=f"\nПриватность: {len(masks.tracks)} масок, {len(masks.mute_intervals)} заглушённых интервалов. Автоматический проход требует просмотра.\n"
        (target/"storyboard.md").write_text(script,encoding="utf-8")
        if config.privacy.redact_text:
            for path in target.glob("*.json"):
                atomic_json(path,redact_tree(read_json(path)))
            (target/"storyboard.md").write_text(redact(script),encoding="utf-8")
        plans.append({"reel":number,"duration":total/30,"source_interval":[episode.start,episode.end],
                      "shots":len(clips),"captions":len(timeline.captions),"performance":meter.result})
    result={"schema_version":2,"plans":plans,"selection_method":config.editing.mode,
            "rejected":selection_report["rejected"] if selection_report else []}
    atomic_json(config.work_dir/"local/plan_report.json",result)
    log("plan","complete",reels=len(plans),selection=config.editing.mode)
    return result
