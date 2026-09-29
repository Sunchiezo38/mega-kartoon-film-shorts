import hashlib
import json
import math
from pathlib import Path
import subprocess
from ..util import read_json,atomic_json,digest,log


def generated_track(config,duration):
    m=config.music
    weights=m.model_dir or config.work_dir/"models/ace-step-v1"
    if not m.model_license_confirmed:
        raise ValueError("Сначала проверьте лицензию точных весов музыкальной модели")
    if not m.python.is_file() or not (weights/"karton-manifest.json").is_file():
        raise ValueError("Музыкальное окружение/веса не подготовлены; выполните scripts/setup_music.ps1")
    manifest=read_json(weights/"karton-manifest.json")
    prompt=("instrumental, calm chamber orchestra, soft strings, harp, gentle flute, spacious, 80 bpm, no vocals"
            if m.preset=="fantasy" else "instrumental, restrained ambient piano, soft warm pads, minimal percussion, calm thoughtful technology explainer, 80 bpm, no vocals")
    seconds=min(45,math.ceil(duration+1))
    identity={"backend":"ACE-Step-v1","revision":manifest["revision"],"prompt":prompt,"duration":seconds,"seed":config.seed,"steps":27}
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    folder=config.work_dir/"cache/music"/key
    folder.mkdir(parents=True,exist_ok=True)
    track=folder/"track.wav"
    if track.is_file() and (folder/"manifest.json").is_file():
        cached=read_json(folder/"manifest.json")
        if cached.get("sha256")==digest(track):
            log("music","complete",cache="hit",backend="ACE-Step-v1")
            return track,read_json(track.with_suffix(".report.json"))
    script=Path(__file__).resolve().parents[3]/"scripts/generate_music.py"
    try:
        # Worker has its own offline guard and releases CUDA memory when it exits.
        result=subprocess.run([str(m.python),str(script),"--duration",str(seconds),"--seed",str(config.seed),
                               "--prompt",prompt,"--weights",str(weights),"--gpu-index",str(config.models.gpu_index),
                               "--output",str(track)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              encoding="utf-8",errors="replace",timeout=600)
        if result.returncode or not track.is_file():
            atomic_json(folder/"failure.json",{"returncode":result.returncode,"stderr_tail":result.stderr[-3000:]})
            raise RuntimeError("ACE-Step не завершил генерацию; см. локальный failure.json")
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ACE-Step превысил ограничение 600 с; worker остановлен") from exc
    report=read_json(track.with_suffix(".report.json"))
    atomic_json(folder/"manifest.json",{"status":"complete","sha256":digest(track),**identity})
    log("music","complete",cache="miss",elapsed_sec=report["elapsed_sec"],backend="ACE-Step-v1")
    return track,report
