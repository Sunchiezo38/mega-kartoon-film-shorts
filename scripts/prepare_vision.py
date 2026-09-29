"""Prepare the small pinned YuNet model; inference does not download it."""
from pathlib import Path
import hashlib
import urllib.request
from karton_motion.util import atomic_json,digest

REVISION="47534e27c9851bb1128ccc0102f1145e27f23f98"
EXPECTED="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
root=Path(__file__).resolve().parents[1]/"models/yunet"
root.mkdir(parents=True,exist_ok=True)
name="face_detection_yunet_2023mar.onnx"
model=root/name
if not model.is_file() or digest(model)!=EXPECTED:
    url=f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{REVISION}/models/face_detection_yunet/{name}"
    with urllib.request.urlopen(url,timeout=60) as response:
        data=response.read(2*1024*1024)
    if hashlib.sha256(data).hexdigest()!=EXPECTED:
        raise ValueError("YuNet model hash mismatch; model was not installed")
    temporary=model.with_suffix(".part")
    temporary.write_bytes(data);temporary.replace(model)
license_url=f"https://raw.githubusercontent.com/opencv/opencv_zoo/{REVISION}/models/face_detection_yunet/LICENSE"
with urllib.request.urlopen(license_url,timeout=30) as response:
    (root/"LICENSE").write_bytes(response.read(65536))
atomic_json(root/"manifest.json",{"repository":"opencv/opencv_zoo","revision":REVISION,"license":"MIT",
                                "license_url":license_url,"sha256":EXPECTED,"file":name})
print("Pinned YuNet ready; CPU inference, no separate framework required")
