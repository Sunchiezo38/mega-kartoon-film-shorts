"""Explicit, network-enabled preparation. Inference commands never download weights."""
import os
from pathlib import Path
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_XET"] = "1"
from huggingface_hub import HfApi, snapshot_download
from karton_motion.util import atomic_json, digest

root = Path(__file__).resolve().parents[1]
repo = "Systran/faster-whisper-small"
revision = HfApi().model_info(repo).sha
target = root / "models" / "whisper-small"
snapshot_download(repo, revision=revision, local_dir=target,
                  allow_patterns=["model.bin", "config.json", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"])
files = {str(p.relative_to(target)): digest(p) for p in target.iterdir() if p.is_file()}
atomic_json(target / "karton-manifest.json", {"repository":repo, "revision":revision, "files":files, "license":"MIT"})
print("Local Whisper weights prepared; revision=" + revision)
