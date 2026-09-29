import importlib.metadata
import json
import platform
import shutil
import sys
from pathlib import Path
import psutil
from ..util import run


def doctor(root: Path):
    tools = {}
    for name in ("ffmpeg", "ffprobe", "git", "gh", "nvidia-smi", "ollama"):
        exe = shutil.which(name)
        tools[name] = {"available": bool(exe)}
        if exe and name in ("ffmpeg", "ffprobe", "git", "gh"):
            tools[name]["version"] = run([exe, "-version" if name.startswith("ff") else "--version"]).splitlines()[0]
    filters = run(["ffmpeg", "-hide_banner", "-filters"]) if tools["ffmpeg"]["available"] else ""
    required = ["subtitles", "overlay", "loudnorm", "sidechaincompress", "fps", "scale", "drawbox"]
    filter_status = {x: x in filters for x in required}
    ram = psutil.virtual_memory()
    gpu = run(["nvidia-smi", "--query-gpu=index,name,driver_version,memory.total,memory.free", "--format=csv"]) if tools["nvidia-smi"]["available"] else None
    packages = {}
    for name in ("pydantic", "Pillow", "numpy", "faster-whisper", "ctranslate2", "scenedetect"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return {"os": platform.platform(), "python": sys.version.split()[0], "tools": tools,
            "filters": filter_status, "packages": packages, "gpu": gpu,
            "ram_available_gib": round(ram.available/2**30,2),
            "disk_free_gib": round(shutil.disk_usage(root).free/2**30,2),
            "gpu_inference_tested": False, "ok": all(filter_status.values())}
