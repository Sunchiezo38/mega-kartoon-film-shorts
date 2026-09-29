from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid

from PIL import Image
from ..config import Config, Editing, Export, ManualEpisode, Rights, Subtitles, load_config
from ..editorial.revision import Edits, edited_timeline, save_revision
from ..framing.privacy import Masks, apply_masks
from ..ingest.probe import probe
from ..jobs.fingerprints import safe_artifact, content_key
from ..jobs.store import QueueStore
from ..jobs.worker import submit
from ..privacy.text import redact_tree, redact
from ..render.timeline import Timeline
from ..util import atomic_json, read_json, digest


class Studio:
    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self.root = self.config_path.parent
        self.config = load_config(self.config_path, validate_inputs=False)
        self.store = QueueStore(self.config.jobs.directory/"queue.sqlite3")
        self.directory = self.root/"local/ui"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.library_file = self.directory/"library.json"
        self.lock = threading.RLock()
        self.library = read_json(self.library_file) if self.library_file.is_file() else []
        if self.config.source.is_file() and not any(Path(item["path"]) == self.config.source for item in self.library):
            self.register(self.config.source, template=self.config)

    def register(self, path: Path, template=None, display_name=None):
        path = path.resolve()
        if not path.is_file() or path.suffix.lower() not in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".mts", ".m2ts", ".mxf"):
            raise ValueError("Выберите существующий локальный видеофайл поддерживаемого формата")
        metadata = probe(path, timestamps=False)
        video = next((item for item in metadata["streams"] if item["codec_type"] == "video"), None)
        if video is None:
            raise ValueError("В файле нет видеодорожки")
        with self.lock:
            existing = next((item for item in self.library if item["sha256"] == metadata["source_sha256"]), None)
            if existing:
                return self.source_summary(existing)
            item = {"id": uuid.uuid4().hex[:16], "path": str(path), "name": display_name or path.name,
                    "sha256": metadata["source_sha256"], "duration": float(metadata["format"]["duration"]),
                    "width": video["width"], "height": video["height"],
                    "template": template.model_dump(mode="json") if template else None}
            self.library.append(item)
            atomic_json(self.library_file, self.library)
            return self.source_summary(item)

    @staticmethod
    def source_summary(item):
        return {key: item[key] for key in ("id", "name", "duration", "width", "height")}

    def source(self, source_id):
        with self.lock:
            item = next((row for row in self.library if row["id"] == source_id), None)
        if item is None:
            raise ValueError("Неизвестный исходник")
        return item

    def job_context(self, job_id):
        row = self.store.get(job_id)
        config = Config.model_validate(json.loads(row["config_json"]))
        return row, config

    def result_folder(self, job_id, reel=1):
        row, config = self.job_context(job_id)
        if row["state"] != "completed" or not row["result_json"]:
            raise ValueError("Результат ещё не завершён")
        result = json.loads(row["result_json"])
        if not any(item["reel"] == reel for item in result["reels"]):
            raise ValueError("Неизвестный ролик")
        return safe_artifact(config.work_dir, result["directory"])/f"reel-{reel:02d}", config

    def jobs(self):
        result = []
        for item in self.store.list(80):
            row, config = self.job_context(item["id"])
            reel_count = len(json.loads(row["result_json"])["reels"]) if row["result_json"] else 0
            result.append({"id": item["id"], "state": item["state"], "stage": item["stage"], "progress": item["progress"],
                           "attempt": item["attempt"], "created": item["created_utc"], "updated": item["updated_utc"],
                           "title": redact(config.rights.title or config.source.stem), "reels": reel_count,
                           "error": redact(item["error_message"] or ""), "mode": config.editing.mode,
                           "current_source": config.source == self.config.source})
        return result

    def state(self):
        return {"sources": [self.source_summary(item) for item in self.library], "jobs": self.jobs(),
                "workspace_id": hashlib.sha256(str(self.config_path).casefold().encode("utf-8")).hexdigest(),
                "models": {"semantic": self.config.models.ollama_model, "asr": self.config.models.whisper_dir.is_dir(),
                           "ocr": (self.config.privacy.ocr_dir/"manifest.json").is_file()},
                "publishing": {"live_enabled": False, "reason": "Аккаунт публикации не выбран; доступен локальный пакет"}}

    def create_job(self, data):
        source = self.source(data["source_id"])
        config = Config.model_validate(source["template"]) if source.get("template") else self.config.model_copy(deep=True)
        if not source.get("template"):
            config.rights = Rights(title=source["name"], source_sha256=source["sha256"])
            config.subtitles = Subtitles()
            config.mode = "universal"
            config.masks_file = None
        config.source = Path(source["path"])
        config.editorial_file = None
        config.campaign.enabled = False
        config.models.language = data.get("language", config.models.language)
        config.content_profile = data.get("profile", "general")
        duration = float(data.get("duration", 45))
        export = config.export.model_dump()
        export.update(count=int(data.get("count",3)), duration=duration,
                      min_duration=max(3,duration-3), max_duration=min(180,duration+3),
                      strict_duration=bool(data.get("strict",False)))
        config.editing = Editing(mode=data.get("mode", "automatic"), end_cta=str(data.get("cta", "")))
        if config.editing.mode == "manual":
            start, end = float(data["start"]), float(data["end"])
            hooks = data.get("hooks") or []
            if len(hooks)!=3 or any(not str(text).strip() for text in hooks):
                raise ValueError("Укажите три честных хука на основе исходника")
            if not 0 <= start < end <= source["duration"]+.05:
                raise ValueError("Интервал выходит за границы исходника")
            config.editing.episodes = [ManualEpisode(start=start, end=end, title=config.rights.title or "Эпизод", hooks=hooks,
                                                     reason="Интервал выбран пользователем в локальном интерфейсе")]
            export.update(min_duration=end-start,max_duration=end-start,duration=end-start,count=1)
        config.export=Export.model_validate(export)
        subtitle = data.get("subtitle_path", "").strip()
        if subtitle:
            path = Path(subtitle).resolve()
            if not path.is_file() or path.suffix.lower() not in (".srt", ".ass", ".ssa", ".vtt"):
                raise ValueError("Не найден поддерживаемый файл субтитров")
            config.subtitles.file = path
        if data.get("rights_confirmed"):
            config.rights.editing_allowed = True
        config = Config.model_validate(config.model_dump(mode="json"))
        store, row = submit(config, force=True)
        return {"job_id": row["id"], "state": row["state"]}

    def detail(self, job_id, reel=1):
        row, config = self.job_context(job_id)
        answer = {"job": next(item for item in self.jobs() if item["id"] == job_id), "events": [
            {"at": event["at_utc"], "stage": event["stage"], "event": event["event"]} for event in self.store.events(job_id)[-30:]]}
        if row["state"] != "completed":
            return answer
        folder, _ = self.result_folder(job_id, reel)
        timeline = read_json(folder/"timeline.json")
        qa = read_json(folder/"qa_report.json")
        report = read_json(folder/"render_report.json")
        base = f"/media/{job_id}/{reel}"
        answer.update({"reel": reel, "timeline": timeline, "timeline_sha256": digest(folder/"timeline.json"),
                       "video": base+"/video.mp4", "cover": base+"/cover.jpg", "qa": qa,
                       "waveform": self.waveform(folder/"video.mp4"),
                       "report": report, "storyboard": (folder/"storyboard.md").read_text(encoding="utf-8"),
                       "review": self.review_status(folder, config),
                       "files": [{"name": name, "url": base+"/"+name} for name in ("video.mp4", "cover.jpg", "timeline.json", "captions.srt", "storyboard.md", "qa_report.json", "privacy.json") if (folder/name).is_file()]})
        return redact_tree(answer)

    def waveform(self, video):
        import numpy as np
        target=self.directory/"waveforms"/(digest(video)+".json")
        if target.is_file():return read_json(target)
        result=subprocess.run(["ffmpeg","-v","error","-i",str(video),"-vn","-ac","1","-ar","8000","-f","f32le","pipe:1"],
                              capture_output=True,timeout=30)
        if result.returncode:return []
        samples=np.frombuffer(result.stdout,dtype="<f4")
        if not len(samples):return []
        peaks=[float(np.max(np.abs(chunk))) if len(chunk) else 0 for chunk in np.array_split(samples,240)]
        maximum=max(peaks) or 1
        values=[round(peak/maximum,4) for peak in peaks]
        atomic_json(target,values)
        return values

    @staticmethod
    def version(folder, config):
        return content_key({"video": digest(folder/"video.mp4"), "timeline": digest(folder/"timeline.json"),
                            "metadata": digest(folder/"hooks.json"), "campaign": config.campaign.model_dump(mode="json"),
                            "rights": config.rights.model_dump(mode="json"), "target_account": None})

    def review_status(self, folder, config):
        identity = self.version(folder, config)
        record = self.directory/"reviews"/(identity+".json")
        checked = read_json(record) if record.is_file() else None
        blockers = config.publication_errors()
        if not checked:
            blockers.append("Не подтверждены полный просмотр, звук и приватность этой версии")
        blockers.append("Не выбран и не проверен аккаунт публикации")
        return {"version": identity, "confirmed": bool(checked), "checks": checked.get("checks", {}) if checked else {},
                "publish_ready": False, "blockers": blockers, "live_network_calls": 0}

    def confirm_review(self, job_id, reel, data):
        folder, config = self.result_folder(job_id, reel)
        identity = self.version(folder, config)
        if data.get("version") != identity:
            raise ValueError("Версия изменилась; просмотрите новый результат")
        checks = data.get("checks", {})
        if not all(checks.get(key) is True for key in ("playback", "audio", "privacy")):
            raise ValueError("Подтвердите просмотр, звук и приватность готового файла")
        if not read_json(folder/"qa_report.json")["technical_pass"]:
            raise ValueError("Техническая проверка не пройдена")
        from ..jobs.store import utc_now
        atomic_json(self.directory/"reviews"/(identity+".json"), {"version": identity, "checks": checks, "at_utc": utc_now(),
                    "scope": "local human review only; no account selected and no publication authorized"})
        return self.review_status(folder, config)

    def revise(self, job_id, reel, data):
        folder, config = self.result_folder(job_id, reel)
        edits = Edits.model_validate(data)
        target = self.directory/"revisions"/(uuid.uuid4().hex+".json")
        timeline = save_revision(folder/"timeline.json", edits, target)
        config = config.model_copy(deep=True)
        config.editorial_file = target
        config.editing = Editing(mode="manual", episodes=[ManualEpisode(start=min(c.source_start for c in timeline.clips),
                        end=max(c.source_end for c in timeline.clips), title=timeline.style.title,
                        hooks=[hook.text for hook in timeline.hooks], selected_hook=timeline.selected_hook,
                        reason="Правка существующей timeline в локальном редакторе; исходная версия сохранена")])
        config.export=Export.model_validate({**config.export.model_dump(),"count":1,
                    "min_duration":timeline.total_frames/30,"max_duration":timeline.total_frames/30,
                    "duration":timeline.total_frames/30,"strict_duration":True})
        config.jobs.directory = self.store.root
        _, row = submit(config, force=True)
        return {"job_id": row["id"], "state": row["state"], "previous_job": job_id, "approval_invalidated": True}

    def preview(self, job_id, reel, data):
        from ..captions.layout import draw_timeline_captions
        from ..render.design import compose_timeline, draw_overlays
        folder, config = self.result_folder(job_id, reel)
        edits = Edits.model_validate(data["edits"])
        if digest(folder/"timeline.json") != edits.base_timeline_sha256:
            raise ValueError("Версия изменилась; откройте её заново")
        timeline = edited_timeline(Timeline.model_validate(read_json(folder/"timeline.json")), edits)
        index = max(0, min(timeline.total_frames-1, int(data.get("frame", 45))))
        clip = next(clip for clip in timeline.clips if clip.output_start <= index < clip.output_end)
        source = timeline.sources[0]
        offset = index-clip.output_start
        filters = f"setpts=(PTS-STARTPTS)/{clip.speed},fps=30:start_time=0,select=eq(n\\,{offset})"
        result = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "file,pipe,crypto,data", "-ss", str(clip.source_start),
                                 "-i", str(config.source), "-an", "-vf", filters, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                                capture_output=True, timeout=30)
        if result.returncode or len(result.stdout) != source.width*source.height*3:
            raise ValueError("Не удалось получить кадр предпросмотра")
        image = Image.frombytes("RGB", (source.width, source.height), result.stdout)
        image = apply_masks(image, clip.source_start+offset/30*clip.speed, Masks(source_sha256=timeline.source_sha256, tracks=timeline.masks))
        image = compose_timeline(image, clip, index, timeline.style)
        image = draw_overlays(image, timeline, index, str(config.font), str(config.font_bold))
        image = draw_timeline_captions(image, timeline.captions, index, str(config.font_bold), timeline.style)
        image.thumbnail((540, 960))
        output = io.BytesIO(); image.save(output, format="JPEG", quality=90)
        return output.getvalue()
