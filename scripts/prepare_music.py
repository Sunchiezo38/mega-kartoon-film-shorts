"""Download explicitly selected ungated Apache-2.0 ACE-Step v1 weights; no inference."""
import os
from pathlib import Path
os.environ["HF_HUB_DISABLE_TELEMETRY"]="1"
os.environ["HF_HUB_DISABLE_XET"]="1"
from huggingface_hub import HfApi,snapshot_download
from karton_motion.util import atomic_json,digest

root=Path(__file__).resolve().parents[1]
repo="ACE-Step/ACE-Step-v1-3.5B"
revision=HfApi().model_info(repo).sha
target=root/"models/ace-step-v1"
snapshot_download(repo,revision=revision,local_dir=target,
    allow_patterns=["ace_step_transformer/*","music_dcae_f8c8/*","music_vocoder/*","umt5-base/*","LICENSE*","README.md"])
files={str(p.relative_to(target)):digest(p) for p in target.rglob("*") if p.is_file() and ".cache" not in p.parts}
atomic_json(target/"karton-manifest.json",{"repository":repo,"revision":revision,"license":"Apache-2.0","files":files})
print("ACE-Step weights prepared: "+revision)
