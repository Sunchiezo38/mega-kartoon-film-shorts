"""Generate owned synthetic moving private data for local masking regression.

The source intentionally contains fictitious identifiers. Keep it under local/;
only the masked output is a review artifact. This is not a real editing demo.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"src"))
from karton_motion.util import atomic_json, digest


def create(folder):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder/"source.mp4"
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 32)
    title = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 42)
    command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1280x720", "-r", "30", "-i", "pipe:0",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8", "-frames:v", "240", "-t", "8",
               "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-threads", "4", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(source)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    truth = []
    try:
        for number in range(240):
            seconds = number/30
            image = Image.new("RGB", (1280, 720), "#192333" if number < 120 else "#26332B")
            draw = ImageDraw.Draw(image)
            draw.text((65, 65), "СИНТЕТИЧЕСКИЕ ДАННЫЕ · ТЕСТ", font=title, fill="#D7F75B")
            x = round(65+number*1.4) if number < 120 else round(610-(number-120)*1.6)
            y = round(230+16*math.sin(seconds*1.1))
            draw.rounded_rectangle((x-24, y-22, x+620, y+230), radius=22, fill="#F0F2F5")
            boxes = []
            for index, line in enumerate(("Email: alice@example.test", "Card: 4111 1111 1111 1111", "Phone: +1 202 555 0147", "ФИО: Иван Тестов")):
                py = y+index*50
                bounds = draw.textbbox((x, py), line, font=font)
                draw.text((x, py), line, font=font, fill="#12151C")
                a, b, c, d = bounds
                boxes.append([a/1280, b/720, (c-a)/1280, (d-b)/720])
            draw.text((65, 610), "Движение → склейка → движение", font=font, fill="#F2F4F8")
            truth.append({"frame": number, "seconds": seconds, "boxes": boxes})
            process.stdin.write(image.tobytes())
        process.stdin.close()
        error = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait(timeout=90):
            raise RuntimeError("Synthetic fixture encoding failed: "+error[:300])
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    (folder/"captions.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nМой контакт: alice@example.test\n\n2\n00:00:04,500 --> 00:00:06,500\nКарта: 4111 1111 1111 1111\n", encoding="utf-8")
    atomic_json(folder/"ground-truth.json", {"synthetic": True, "frames": truth, "cuts": [0, 4, 8], "source_sha256": digest(source)})
    config = {"source": str(source.resolve()), "work_dir": str((folder/"work").resolve()), "cache_dir": str((ROOT/"cache").resolve()),
              "jobs": {"directory": str((ROOT/"local/jobs").resolve())},
              "models": {"whisper_dir": str((ROOT/"models/whisper-small").resolve()), "face_detector": str((ROOT/"models/yunet/face_detection_yunet_2023mar.onnx").resolve()), "language": "ru"},
              "export": {"duration": 8, "min_duration": 8, "max_duration": 8, "strict_duration": True, "count": 1},
              "editing": {"mode": "manual", "episodes": [{"start": 0, "end": 8, "title": "ТЕСТ ПРИВАТНОСТИ",
                  "hooks": ["Проверяем маски в движении", "Контакты скрываются локально", "Синтетический тест защиты данных"],
                  "reason": "Собственные синтетические ассеты; проверка масок и экспортов, не пример содержательного монтажа."}], "end_cta": "Синтетический тест завершён"},
              "subtitles": {"file": str((folder/"captions.srt").resolve()), "verify_sync": False},
              "content_profile": "screen", "privacy": {"ocr_dir": str((ROOT/"models/ocr").resolve())},
              "rights": {"title": "Synthetic privacy regression", "creator": "Local procedural generator", "license": "owned-synthetic",
                         "editing_allowed": True, "commercial_allowed": True, "publishing_allowed": False, "verified": True,
                         "source_sha256": digest(source)}, "music": {"backend": "none"}}
    (folder/"config.yaml").write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(json.dumps({"source": str(source), "frames": 240, "seconds": 8, "synthetic": True}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=ROOT/"local/privacy-fixture")
    create(parser.parse_args().directory)
