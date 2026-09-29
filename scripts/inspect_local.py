"""Initial local-only visual sample; no source pixels leave localhost."""
import json
from pathlib import Path
from karton_motion.config import load_config
from karton_motion.analysis.local_models import visual_sample
from karton_motion.util import atomic_json

cfg=load_config(Path("config.yaml"))
result,metrics=visual_sample(cfg,30)
atomic_json(Path("local/visual_sample.json"),{"source_time":30,"analysis":result,"metrics":metrics})
print(json.dumps({"analysis":result,"metrics":metrics},ensure_ascii=False))
