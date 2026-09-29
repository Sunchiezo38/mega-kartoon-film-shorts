"""Explicit model download; OCR inference itself never accesses the network."""
from pathlib import Path
import os
import urllib.request
from karton_motion.util import atomic_json, digest

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT/"models/ocr"
REVISION = "549847df506a32421086d2a08d19646ee958a6e0"
MODELS = {
    "det.onnx": ("PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx", "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae"),
    "rec.onnx": ("PP-OCRv5/rec/cyrillic_PP-OCRv5_rec_mobile.onnx", "90f761b4bfcce0c8c561c0cb5c887b0971d3ec01c32164bdf7374a35b0982711"),
}


def main():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    records=[]
    for name,(remote,expected) in MODELS.items():
        url="https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/"+remote
        target=DIRECTORY/name
        if not target.is_file() or digest(target)!=expected:
            partial=target.with_suffix(".part")
            request=urllib.request.Request(url,headers={"User-Agent":"Karton-Motion-Studio-model-setup"})
            with urllib.request.urlopen(request,timeout=120) as response,partial.open("wb") as output:
                while data:=response.read(1024*1024):output.write(data)
            if digest(partial)!=expected:
                raise ValueError("OCR model SHA-256 mismatch")
            os.replace(partial,target)
        records.append({"filename":name,"source":url,"sha256":expected,"bytes":target.stat().st_size})
    for filename in ("LICENSE","README.md"):
        url=f"https://raw.githubusercontent.com/RapidAI/RapidOCR/{REVISION}/{filename}"
        with urllib.request.urlopen(url,timeout=30) as response:
            (DIRECTORY/filename).write_bytes(response.read())
    atomic_json(DIRECTORY/"manifest.json",{"version":"PP-OCRv5 / RapidOCR models v3.9.2",
        "source_revision":REVISION,"license":"Apache-2.0; upstream PaddleOCR/Baidu weights, RapidAI ONNX conversion",
        "models":records,"code_backend":"existing onnxruntime CPU and OpenCV; no additional OCR package installed"})
    print({"downloaded_models":len(records),"total_bytes":sum(item["bytes"] for item in records)})


if __name__=="__main__":main()
