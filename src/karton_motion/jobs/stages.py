from __future__ import annotations

from html import escape
import os
from pathlib import Path
import shutil
import uuid
from ..util import atomic_json, read_json, digest
from ..privacy.text import redact
from .fingerprints import artifacts, safe_artifact


def execute(stage, config):
    root = config.work_dir
    if stage == "analysis":
        from ..editorial.prepare import analyze
        analyze(config)
        return [root/"local/analysis.json", root/"local/analysis-performance.json"]
    if stage == "plan":
        from ..editorial.prepare import make_plans
        result = make_plans(config)
        paths = [root/"local/plan_report.json"]
        for item in result["plans"]:
            paths.extend(path for path in (root/f"local/plans/reel-{item['reel']:02d}").iterdir() if path.is_file())
        return paths
    if stage == "render":
        from ..render.compositor import render_reel
        revision = uuid.uuid4().hex
        staging = root/"staging"/revision
        complete = root/"rendered"/revision
        plans = read_json(root/"local/plan_report.json")["plans"]
        if not plans:
            raise ValueError("No acceptable episodes; no empty export will be produced")
        reels = []
        for batch_index,plan in enumerate(plans):
            os.environ["KARTON_RENDER_INDEX"]=str(batch_index)
            os.environ["KARTON_RENDER_COUNT"]=str(len(plans))
            number = plan["reel"]
            render_reel(config, number, destination=staging/f"reel-{number:02d}")
            reels.append({"reel": number, "directory": (complete/f"reel-{number:02d}").relative_to(root).as_posix()})
        complete.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, complete)
        index = root/"local/render-index.json"
        atomic_json(index, {"revision": revision, "reels": reels})
        return [index, *(path for path in complete.rglob("*") if path.is_file())]
    if stage == "qa":
        from ..qa.technical import check
        paths, results = [], []
        for reel in read_json(root/"local/render-index.json")["reels"]:
            folder = safe_artifact(root, reel["directory"])
            result = check(folder/"video.mp4")
            paths.append(folder/"qa_report.json")
            results.append({"reel": reel["reel"], "technical_pass": result["technical_pass"]})
            if not result["technical_pass"]:
                raise ValueError("Technical checks failed; inspect the job's qa_report.json")
        index = root/"local/qa-index.json"
        atomic_json(index, {"reels": results})
        return [index, *paths]
    if stage == "export":
        revision = uuid.uuid4().hex
        staging = root/"staging"/revision
        complete = root/"results"/revision
        staging.mkdir(parents=True)
        reels = read_json(root/"local/render-index.json")["reels"]
        result_reels = []
        for reel in reels:
            source = safe_artifact(root, reel["directory"])
            if not read_json(source/"qa_report.json")["technical_pass"]:
                raise ValueError("Export requires a successful technical report")
            name = f"reel-{reel['reel']:02d}"
            shutil.copytree(source, staging/name)
            result_reels.append({"reel": reel["reel"], "directory": name,
                                 "video_sha256": digest(staging/name/"video.mp4")})
        links = "".join(f'<li><a href="{item["directory"]}/index.html">Ролик {item["reel"]}</a></li>' for item in result_reels)
        (staging/"index.html").write_text(
            '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Локальная студия · Готовые ролики</title><style>body{background:#101115;color:#f4f4f8;font:18px system-ui;max-width:760px;margin:80px auto;padding:24px}a{color:#d7f75b}li{padding:12px}</style>'
            f'<h1>{escape(redact(config.rights.title or "Готовые ролики"))}</h1><p>Технические проверки пройдены. Проверьте содержание, движение и звук перед публикацией.</p><ul>{links}</ul>', encoding="utf-8")
        entries = artifacts(staging, [path for path in staging.rglob("*") if path.is_file()])
        atomic_json(staging/"bundle-manifest.json", {"schema_version": 1, "reels": result_reels,
                    "files": entries, "publication_state": "unreviewed", "publish_ready": False})
        complete.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, complete)
        pointer = root/"result.json"
        atomic_json(pointer, {"directory": complete.relative_to(root).as_posix(),
                              "index": (complete/"index.html").relative_to(root).as_posix(),
                              "reels": result_reels, "publish_ready": False})
        return [pointer, *(path for path in complete.rglob("*") if path.is_file())]
    raise ValueError("Unknown processing stage")
