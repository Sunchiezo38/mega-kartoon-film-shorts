"""Stage dependencies and content verification, independent of output folders."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from ..config import Config
from ..util import digest

ROOT = Path(__file__).resolve().parents[1]
HANDLERS = {
    "analysis": ["editorial/prepare.py", "analysis/local_models.py", "analysis/subtitle_sync.py", "ingest/probe.py", "ingest/subtitles.py", "storage/offline.py"],
    "plan": ["editorial/prepare.py", "editorial/selection.py", "analysis/semantic_model.py", "analysis/framing.py", "framing/composition.py", "framing/privacy.py", "privacy/plan.py", "privacy/tracking.py", "privacy/ocr.py", "privacy/text.py", "captions/layout.py", "render/timeline.py", "domain/media.py"],
    "render": ["render/compositor.py", "render/design.py", "render/encode.py", "captions/layout.py", "music/mix.py", "framing/privacy.py", "privacy/text.py", "domain/media.py"],
    "qa": ["qa/technical.py", "ingest/probe.py", "music/mix.py", "render/timeline.py"],
    "export": ["jobs/stages.py"],
}


def content_key(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def inputs_for(config: Config) -> dict:
    paths = {"source": config.source, "subtitles": config.subtitles.file,
             "reference_subtitles": config.subtitles.reference_file, "font": config.font,
             "font_bold": config.font_bold, "masks": config.masks_file,
             "music": config.music.track, "face_model": config.models.face_detector,
             "asr_manifest": config.models.whisper_dir/"karton-manifest.json"}
    paths["editorial_revision"]=config.editorial_file
    if config.privacy.scan_visual:
        paths["ocr_manifest"]=config.privacy.ocr_dir/"manifest.json"
    result = {}
    if config.editing.mode=="automatic":
        from ..analysis.semantic_model import model_manifest
        paths["semantic_manifest"]=model_manifest(config)
    for name, path in paths.items():
        if path is not None:
            result[name] = {"path": str(path.resolve()), "sha256": digest(path) if path.is_file() else None}
    return result


def verify_inputs(inputs: dict):
    for name, value in inputs.items():
        path = Path(value["path"])
        current = digest(path) if path.is_file() else None
        if current != value["sha256"]:
            raise ValueError(f"Input '{name}' changed after submission; submit a new job")


def request_key(config: Config, inputs: dict):
    settings = config.model_dump(mode="json", exclude={"work_dir", "cache_dir", "jobs"})
    return content_key({"settings": settings, "inputs": inputs})


def stage_key(stage: str, config: Config, inputs: dict, previous: list[dict]):
    settings = config.model_dump(mode="json")
    if stage == "analysis":
        options = {key: settings[key] for key in ("models", "mode", "subtitles", "resources", "seed")}
        options["models"]={key:settings["models"][key] for key in ("whisper_dir","asr_device","asr_compute","gpu_index","language")}
        options["subtitles"] = {key: settings["subtitles"][key] for key in ("file", "reference_file", "language", "encoding", "offset_seconds", "verify_sync")}
        options["intervals"] = [[item.start, item.end] for item in config.editing.episodes] if config.editing.mode=="manual" else []
        assets = {key: inputs.get(key) for key in ("source", "subtitles", "reference_subtitles", "asr_manifest")}
    elif stage == "plan":
        options = {key: settings[key] for key in ("editing", "export", "reframe", "subtitles", "rights", "campaign", "music", "content_profile", "privacy", "seed")}
        options["semantic_model"]={key:settings["models"][key] for key in ("ollama_model","num_ctx")}
        assets = {key: inputs.get(key) for key in ("face_model", "font", "font_bold", "masks", "semantic_manifest", "ocr_manifest", "editorial_revision")}
    elif stage == "render":
        options = {key: settings[key] for key in ("music", "export", "campaign")}
        assets = {key: inputs.get(key) for key in ("music", "font", "font_bold", "source")}
    else:
        options, assets = {}, {}
    handlers = {name: digest(ROOT/name) for name in HANDLERS[stage]}
    if stage=="plan":handlers["editorial/revision.py"]=digest(ROOT/"editorial/revision.py")
    handlers["jobs/stages.py"] = digest(ROOT/"jobs/stages.py")
    return content_key({"schema": 1, "stage": stage, "options": options, "assets": assets,
                        "upstream": previous, "handlers": handlers})


def safe_artifact(root: Path, relative: str) -> Path:
    path = (root/relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Artifact path escapes the job workspace")
    return path


def artifacts(root: Path, paths: list[Path]) -> list[dict]:
    result = []
    for path in sorted(set(paths)):
        relative = path.resolve().relative_to(root.resolve()).as_posix()
        safe_artifact(root, relative)
        result.append({"path": relative, "sha256": digest(path), "bytes": path.stat().st_size})
    return result


def checkpoint_valid(root: Path, checkpoint: dict | None, key: str) -> bool:
    if not checkpoint or checkpoint["state"] != "complete" or checkpoint["cache_key"] != key:
        return False
    try:
        entries = json.loads(checkpoint["artifacts_json"])
        if not entries:
            return False
        for entry in entries:
            path = safe_artifact(root, entry["path"])
            if not path.is_file() or path.stat().st_size != entry["bytes"] or digest(path) != entry["sha256"]:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False
