"""Real ASR inference with blocked network; no global firewall changes."""
from pathlib import Path
from karton_motion.config import load_config
from karton_motion.util import digest,atomic_json
from karton_motion.storage.offline import OfflineGuard

config=load_config(Path("config.yaml"))
config.seed+=1  # Deliberate cache miss to exercise actual local model inference.
with OfflineGuard(allow_loopback=False) as guard:
    from karton_motion.analysis.local_models import transcribe
    result=transcribe(config,digest(config.source))
    atomic_json(config.work_dir/"local/offline_report.json",{"actual_asr_inference":True,
        "elapsed_sec":result["elapsed_sec"],"nonlocal_attempts":len(guard.blocked),
        "scope":"Python worker sockets blocked; OS adapters and other applications unchanged"})
