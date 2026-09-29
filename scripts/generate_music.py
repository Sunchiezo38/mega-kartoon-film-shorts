"""Standalone offline music worker, run with local/music-env/Scripts/python.exe."""
import argparse
import os
from pathlib import Path
import sys
import subprocess
import time

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"src"))
from karton_motion.util import atomic_json,read_json,digest
from karton_motion.storage.offline import OfflineGuard

parser=argparse.ArgumentParser()
parser.add_argument("--prompt",default="instrumental, calm chamber orchestra, soft strings, harp, gentle flute, spacious, 80 bpm, no vocals")
parser.add_argument("--duration",type=float,default=12)
parser.add_argument("--seed",type=int,default=38)
parser.add_argument("--steps",type=int,default=27)
parser.add_argument("--gpu-index",type=int,default=1)
parser.add_argument("--weights",type=Path,default=root/"models/ace-step-v1")
parser.add_argument("--output",type=Path,default=root/"previews/music/calm.wav")
args=parser.parse_args()
if not 4<=args.duration<=45:raise ValueError("Duration must be 4..45 seconds")
args.output=args.output.resolve();args.output.parent.mkdir(parents=True,exist_ok=True)
weights=args.weights.resolve()
manifest=read_json(weights/"karton-manifest.json")
for name,expected in manifest["files"].items():
    if digest(weights/name)!=expected:raise ValueError("Music checkpoint integrity failure")
gpu_ids=subprocess.check_output(["nvidia-smi","--query-gpu=uuid","--format=csv,noheader"],text=True).splitlines()
os.environ["CUDA_DEVICE_ORDER"]="PCI_BUS_ID"
os.environ["CUDA_VISIBLE_DEVICES"]=gpu_ids[args.gpu_index].strip()
os.environ["TOKENIZERS_PARALLELISM"]="false"
with OfflineGuard(allow_loopback=False) as guard:
    import torch
    from acestep.pipeline_ace_step import ACEStepPipeline
    if not torch.cuda.is_available():raise RuntimeError("Music worker needs the tested CUDA device")
    torch.cuda.reset_peak_memory_stats()
    start=time.perf_counter()
    engine=ACEStepPipeline(checkpoint_dir=str(weights),device_id=0,dtype="bfloat16",
                           torch_compile=False,cpu_offload=True,overlapped_decode=True)
    result=engine(audio_duration=args.duration,prompt=args.prompt,lyrics="[instrumental]",
                  infer_step=args.steps,guidance_scale=15,manual_seeds=[args.seed],
                  batch_size=1,save_path=str(args.output))
    report={"backend":"ACE-Step-v1-3.5B","revision":manifest["revision"],"license":"Apache-2.0",
            "gpu":torch.cuda.get_device_name(0),"gpu_uuid":gpu_ids[args.gpu_index].strip(),
            "code_commit":"1bee4c9f5b43e30995f8d4d33b3919197ce1bd68","seed":args.seed,
            "duration_requested":args.duration,"steps":args.steps,"prompt":args.prompt,
            "elapsed_sec":round(time.perf_counter()-start,3),"torch":torch.__version__,
            "peak_vram_allocated_mib":round(torch.cuda.max_memory_allocated()/2**20),
            "peak_vram_reserved_mib":round(torch.cuda.max_memory_reserved()/2**20),
            "nonlocal_connection_attempts":len(guard.blocked),"listening_reviewed":False}
    atomic_json(args.output.with_suffix(".report.json"),report)
    print(report)
