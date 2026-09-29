from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
import wave
import numpy as np
from ..util import run,atomic_json


def loudness(path: Path,target=-16,peak=-1):
    result=subprocess.run(["ffmpeg","-hide_banner","-i",str(path),"-vn","-af",
            f"loudnorm=I={target}:TP={peak}:LRA=11:print_format=json","-f","null","-"],
            capture_output=True,encoding="utf-8",errors="replace",timeout=600)
    blocks=re.findall(r'\{\s*"input_i".*?\}',result.stderr,re.S)
    if result.returncode or not blocks:raise RuntimeError("Не удалось измерить LUFS")
    data=json.loads(blocks[-1])
    return {k:float(v) if k!="normalization_type" and math.isfinite(float(v)) else (v if k=="normalization_type" else None) for k,v in data.items()}


def normalize(source: Path,target: Path,level=-16,peak=-1):
    measured=loudness(source,level,peak)
    if measured["input_i"] is None:
        run(["ffmpeg","-v","error","-y","-i",source,"-ar","48000","-ac","2",target])
        return measured
    filt=(f"loudnorm=I={level}:TP={peak}:LRA=11:measured_I={measured['input_i']}:"
          f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
          f"measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true")
    run(["ffmpeg","-v","error","-y","-i",source,"-af",filt,"-ar","48000","-ac","2",target])
    return loudness(target,level,peak)


def save_wave(path,data,rate=48000):
    path.parent.mkdir(parents=True,exist_ok=True)
    with wave.open(str(path),"wb") as f:
        f.setnchannels(2);f.setsampwidth(2);f.setframerate(rate)
        stereo=data if data.ndim==2 else np.column_stack([data,data])
        f.writeframes((np.clip(stereo,-1,1)*32767).astype("<i2").tobytes())


def sound_design(path,duration,seed=38):
    rate=48000
    rng=np.random.default_rng(seed)
    data=np.zeros(round(duration*rate),dtype=np.float64)
    for start,length,amplitude in ((.04,.22,.07),(max(0,duration-.38),.22,.04)):
        t=np.arange(round(length*rate))/rate
        envelope=np.sin(np.pi*t/length)**2
        noise=rng.normal(0,1,len(t))
        noise=np.convolve(noise,np.ones(22)/22,mode="same")
        cue=(noise+0.15*np.sin(2*np.pi*(170*t+230*t*t)))*envelope*amplitude
        begin=round(start*rate);end=min(len(data),begin+len(cue))
        data[begin:end]+=cue[:end-begin]
    save_wave(path,data)


def continuous_audio_clips(clips):
    result=[]
    for clip in clips:
        if result and result[-1].source_id==clip.source_id and abs(result[-1].source_end-clip.source_start)<1e-4 and result[-1].output_end==clip.output_start and result[-1].speed==clip.speed:
            previous=result[-1]
            result[-1]=previous.model_copy(update={"source_end":clip.source_end,"source_out":clip.source_out,
                                                   "output_end":clip.output_end,"crop":[]})
        else:
            result.append(clip.model_copy())
    return result


def audio_cache_key(config,timeline,transcript):
    import hashlib
    import json
    from ..util import digest
    content={"source":timeline.source_sha256,"clips":[clip.model_dump(exclude={"crop","reason","layout"}) for clip in continuous_audio_clips(timeline.clips)],
             "mute_intervals":timeline.mute_intervals,"automation":[layer.model_dump() for layer in timeline.audio],
             "music":config.music.model_dump(mode="json"),"version":"audio-v3-continuous-source",
             "track_sha256":digest(config.music.track) if config.music.track and config.music.track.is_file() else None,
             "speech":transcript["segments"] if config.music.backend!="none" else None}
    return hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def mix_audio(config,timeline,masks,transcript,folder):
    folder.mkdir(parents=True,exist_ok=True)
    duration=timeline.total_frames/30
    cuts=[]
    for i,clip in enumerate(continuous_audio_clips(timeline.clips)):
        cut=folder/f"audio-cut-{i}.wav"
        filt=f"atrim=start=0:end={clip.source_end-clip.source_start},asetpts=PTS-STARTPTS"
        if clip.speed!=1:filt+=f",atempo={clip.speed}"
        for start,end in masks.mute_intervals:
            a=max(start,clip.source_start);b=min(end,clip.source_end)
            if b>a:filt+=f",volume=0:enable='between(t,{(a-clip.source_start)/clip.speed},{(b-clip.source_start)/clip.speed})'"
        try:
            filt+=f",apad,atrim=duration={(clip.output_end-clip.output_start)/30}"
            run(["ffmpeg","-v","error","-y","-ss",clip.source_start,"-t",clip.source_end-clip.source_start,
                 "-protocol_whitelist","file,pipe,crypto,data","-i",config.source,"-vn","-af",filt,
                 "-ar","48000","-ac","2","-c:a","pcm_s16le",cut])
        except RuntimeError:
            # Missing audio is a supported action/no-speech input; probe decides, not arbitrary errors.
            from ..ingest.probe import probe
            if any(s["codec_type"]=="audio" for s in probe(config.source,timestamps=False)["streams"]):raise
            save_wave(cut,np.zeros(round((clip.output_end-clip.output_start)/30*48000)))
        cuts.append(cut)
    arrays=[]
    for cut in cuts:
        with wave.open(str(cut),"rb") as f:arrays.append(np.frombuffer(f.readframes(f.getnframes()),dtype="<i2").reshape(-1,2).astype(np.float64)/32768)
    speech=np.concatenate(arrays)
    total=round(duration*48000)
    speech=np.pad(speech,((0,max(0,total-len(speech))),(0,0)))[:total]
    backend=config.music.backend
    metrics={"backend":backend,"measured_bpm":None,"beat_confidence":0,"ducking_control":"ASR speech intervals, not raw sound energy"}
    if backend!="none" and config.music.source_contains_music!="no" and not config.music.allow_layering:
        metrics["requested_backend"]=backend
        metrics["backend"]="none"
        metrics["fallback_reason"]="Original music is present or unclassified; automatic music layering is disabled"
        backend="none"
    track=None
    if backend=="ace_step":
        from .providers import generated_track
        try:
            track,generation_report=generated_track(config,duration)
            metrics["generation"]=generation_report
        except (RuntimeError,ValueError):
            if config.music.track and config.music.rights_confirmed and config.music.license_reference.strip():
                track=config.music.track
                metrics["backend"]="library"
                metrics["fallback_reason"]="ACE-Step unavailable; configured licensed library track"
            else:raise
    if backend=="library":
        m=config.music
        if not m.track or not m.track.is_file() or not m.rights_confirmed or not m.license_reference.strip():
            raise ValueError("Нужны локальный трек и подтверждённые права на него")
        track=m.track
    if track is not None:
        m=config.music
        normalized=folder/"music-normalized.wav"
        metrics["music_pre_duck_loudness"]=normalize(track,normalized,m.music_lufs,m.true_peak)
        with wave.open(str(normalized),"rb") as f:music=np.frombuffer(f.readframes(f.getnframes()),dtype="<i2").reshape(-1,2).astype(np.float64)/32768
        if len(music)<total:raise ValueError("Трек короче ролика: выберите длинный трек или подготовьте переход")
        music=music[:total]
        from .beats import beat_map
        metrics.update(beat_map(music))
        envelope=np.ones(total)
        for clip in timeline.clips:
            for segment in transcript["segments"]:
                a=max(segment["start"],clip.source_start);b=min(segment["end"],clip.source_end)
                if b>a:
                    start=round((clip.output_start/30+(a-clip.source_start)/clip.speed)*48000)
                    end=round((clip.output_start/30+(b-clip.source_start)/clip.speed)*48000)
                    envelope[max(0,start):min(total,end)]=.23
        # Slow gain envelope prevents clicks and pumping; no engine-triggered compression.
        kernel=np.ones(9601)/9601
        envelope=np.convolve(np.pad(envelope,(4800,4800),mode="edge"),kernel,mode="valid")
        fade=min(48000,total//4)
        envelope[:fade]*=np.linspace(0,1,fade);envelope[-fade:]*=np.linspace(1,0,fade)
        speech+=music*envelope[:,None]
    if timeline.audio:
        original=next((layer for layer in timeline.audio if layer.role=="original"),None)
        if original and original.gain:
            sample_points=[point.frame/30*48000 for point in original.gain]
            amplitudes=[10**(point.db/20) for point in original.gain]
            envelope=np.interp(np.arange(total),sample_points,amplitudes)
            speech*=envelope[:,None]
    peak=float(np.max(np.abs(speech))) if len(speech) else 0
    metrics["pre_normalization_peak"]=peak
    if peak>0.98:
        speech*=0.98/peak
        metrics["pre_normalization_attenuation_db"]=round(float(20*np.log10(0.98/peak)),3)
    raw=folder/"mix-raw.wav";save_wave(raw,speech)
    target=folder/"mix.wav"
    # Leave headroom for AAC reconstruction; QA measures the final encoded file.
    metrics["final_loudness"]=normalize(raw,target,config.music.mix_lufs,config.music.true_peak-0.5)
    atomic_json(folder/"audio_report.json",metrics)
    return target,metrics
