from __future__ import annotations

from pathlib import Path
from typing import Literal
import re
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)


class Export(Strict):
    width: Literal[1080] = 1080
    height: Literal[1920] = 1920
    fps: Literal[30] = 30
    duration: float = Field(45, ge=3, le=180)
    min_duration: float = Field(42, ge=3, le=180)
    max_duration: float = Field(48, ge=3, le=180)
    strict_duration: bool = False
    count: int = Field(3, ge=1, le=10)
    crf: int = Field(18, ge=10, le=28)
    encoder: Literal["libx264"] = "libx264"

    @model_validator(mode="after")
    def budget(self):
        if self.min_duration > self.max_duration:
            raise ValueError("export.min_duration не может превышать max_duration")
        return self


class SafeZone(Strict):
    top: int = Field(150, ge=150)
    bottom: int = Field(250, ge=250)
    side: int = Field(80, ge=40, le=160)


class Campaign(Strict):
    enabled: bool = False
    placement: Literal["middle", "end", "both"] = "middle"
    duration: float = Field(4.5, ge=4, le=5)
    start: float = Field(15, ge=15, le=16)
    offer: str = ""
    full_offer: str = ""
    brand: str = "Картон"
    cta: str = "Подробнее →"
    advertiser: str = ""
    advertiser_url: str = ""
    erid: str = ""
    claims_confirmed: bool = False
    brand_confirmed: bool = False
    logo: Path | None = None
    template: Literal["card", "editorial", "action"] = "card"
    accent: str = "#DEDEDE"

    @model_validator(mode="after")
    def valid(self):
        if not self.enabled:
            return self
        if self.start + self.duration > 20 + 1e-7:
            raise ValueError("Вся реклама middle должна помещаться в 15–20 секунд")
        if len((self.offer + " " + self.brand + " " + self.cta).split()) > 8:
            raise ValueError("Не более 8 рекламных слов одновременно (включая CTA и бренд)")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.accent):
            raise ValueError("accent должен быть цветом #RRGGBB")
        return self


class Models(Strict):
    whisper_dir: Path = Path("models/whisper-small")
    asr_device: Literal["cpu", "cuda"] = "cpu"
    asr_compute: Literal["int8", "float16", "int8_float16"] = "int8"
    gpu_index: int = Field(1, ge=0)
    ollama_model: str = "qwen3.5:9b"
    ollama_models_dir: Path | None = None
    ollama_url: Literal["http://127.0.0.1:11434"] = "http://127.0.0.1:11434"
    num_ctx: int = Field(4096, ge=2048, le=8192)
    language: str = "ru"
    face_detector: Path = Path("models/yunet/face_detection_yunet_2023mar.onnx")


class Music(Strict):
    backend: Literal["none", "library", "ace_step"] = "none"
    track: Path | None = None
    rights_confirmed: bool = False
    license_reference: str = ""
    model_dir: Path | None = None
    model_license_confirmed: bool = False
    python: Path = Path("local/music-env/Scripts/python.exe")
    music_lufs: float = -18
    mix_lufs: float = -16
    true_peak: float = -1
    preset: Literal["neutral", "fantasy"] = "neutral"
    source_contains_music: Literal["unknown", "yes", "no"] = "unknown"
    allow_layering: bool = False


class ManualEpisode(Strict):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    title: str
    hooks: list[str] = Field(min_length=3, max_length=3)
    selected_hook: int = Field(0, ge=0, le=2)
    reason: str
    beginning: str = ""
    development: str = ""
    resolution: str = ""

    @model_validator(mode="after")
    def interval(self):
        if self.end <= self.start:
            raise ValueError("editing.episodes: end должен быть больше start")
        return self


class Editing(Strict):
    mode: Literal["automatic", "manual"] = "automatic"
    episodes: list[ManualEpisode] = Field(default_factory=list)
    end_cta: str = ""
    min_score: float = Field(0.62, ge=0, le=1)
    max_overlap: float = Field(0.25, ge=0, le=1)
    max_candidates: int = Field(12, ge=1, le=30)
    semantic_window_seconds: int = Field(120, ge=60, le=240)


class Subtitles(Strict):
    enabled: bool = True
    file: Path | None = None
    reference_file: Path | None = None
    language: str = "ru"
    encoding: str = "auto"
    offset_seconds: float = Field(0, ge=-60, le=60)
    size: int = Field(58, ge=36, le=84)
    max_chars: int = Field(34, ge=16, le=48)
    max_lines: Literal[1, 2] = 2
    word_confidence: float = Field(0.8, ge=0, le=1)
    verify_sync: bool = True


class Reframe(Strict):
    mode: Literal["auto", "fit", "crop", "cinema"] = "auto"
    sample_fps: float = Field(2, ge=0.5, le=8)
    center: float = Field(0.5, ge=0, le=1)
    min_face_confidence: float = Field(0.7, ge=0, le=1)


class Privacy(Strict):
    redact_text: bool = True
    scan_visual: bool = True
    require_review: bool = True
    ocr_dir: Path = Path("models/ocr")
    sample_fps: float = Field(2, ge=.5, le=8)


class Rights(Strict):
    title: str = ""
    creator: str = ""
    source_url: str = ""
    license: str = "unverified"
    evidence_url: str = ""
    attribution: str = ""
    source_sha256: str = ""
    editing_allowed: bool = False
    commercial_allowed: bool = False
    publishing_allowed: bool = False
    verified: bool = False
    checked_on: str = ""


class Resources(Strict):
    cpu_threads: int = Field(16, ge=1, le=64)
    gpu_indices: list[int] = Field(default_factory=lambda: [1, 0])
    ram_limit_gb: int = Field(48, ge=2, le=256)
    reserve_vram_mb: int = Field(768, ge=256)
    cpu_fallback: bool = True


class Jobs(Strict):
    directory: Path = Path("local/jobs")


class Config(Strict):
    source: Path
    work_dir: Path = Path(".")
    cache_dir: Path | None = None
    jobs: Jobs = Field(default_factory=Jobs)
    export: Export = Field(default_factory=Export)
    safe_zone: SafeZone = Field(default_factory=SafeZone)
    campaign: Campaign = Field(default_factory=Campaign)
    models: Models = Field(default_factory=Models)
    music: Music = Field(default_factory=Music)
    mode: Literal["universal", "film"] = "universal"
    editing: Editing = Field(default_factory=Editing)
    subtitles: Subtitles = Field(default_factory=Subtitles)
    reframe: Reframe = Field(default_factory=Reframe)
    privacy: Privacy = Field(default_factory=Privacy)
    rights: Rights = Field(default_factory=Rights)
    resources: Resources = Field(default_factory=Resources)
    font: Path = Path("C:/Windows/Fonts/arial.ttf")
    font_bold: Path = Path("C:/Windows/Fonts/arialbd.ttf")
    seed: int = 38
    masks_file: Path | None = None
    editorial_file: Path | None = None
    content_profile: Literal["screen", "speech", "action", "math", "general"] = "general"

    @property
    def cache_root(self) -> Path:
        return self.cache_dir if self.cache_dir is not None else self.work_dir/"cache"

    @model_validator(mode="after")
    def timing(self):
        if not self.campaign.enabled:
            return self
        if self.campaign.placement in ("middle", "both"):
            if self.export.duration < self.campaign.start + self.campaign.duration + 3:
                raise ValueError("После рекламы нужны отдельные 3 секунды CTA; увеличьте duration")
        if self.campaign.placement == "both" and self.export.duration - self.campaign.duration < self.campaign.start + self.campaign.duration:
            raise ValueError("Средняя и финальная реклама пересекаются")
        return self

    def publication_errors(self) -> list[str]:
        c = self.campaign
        errors = []
        if c.enabled and (not c.advertiser.strip() or c.advertiser.strip().lower() in ("todo", "test", "рекламодатель")):
            errors.append("Не заполнены сведения о рекламодателе")
        if c.enabled and not c.erid.strip():
            errors.append("Не заполнен erid")
        if c.enabled and not c.claims_confirmed:
            errors.append("Рекламный оффер не подтверждён")
        if c.enabled and (not c.brand_confirmed or not c.logo or not c.logo.is_file()):
            errors.append("Нет подтверждённых бренд-ассетов")
        if self.music.backend == "library" and (not self.music.rights_confirmed or not self.music.license_reference.strip()):
            errors.append("Не подтверждены права на музыку")
        if not self.rights.verified or not self.rights.publishing_allowed:
            errors.append("Не подтверждены права на публикацию исходного материала")
        return errors


def load_config(path: Path, *, validate_inputs: bool = True) -> Config:
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    config = Config.model_validate(data)
    base = path.resolve().parent
    for obj, names in ((config, ("source", "work_dir", "cache_dir", "font", "font_bold", "masks_file", "editorial_file")),
                       (config.jobs, ("directory",)),
                       (config.models, ("whisper_dir", "face_detector", "ollama_models_dir")), (config.music, ("track", "model_dir", "python")),
                       (config.campaign, ("logo",)),
                       (config.privacy, ("ocr_dir",)),
                       (config.subtitles, ("file", "reference_file"))):
        for name in names:
            val = getattr(obj, name)
            if val is not None and not val.is_absolute():
                setattr(obj, name, (base / val).resolve())
    # The editor can start with an empty library. CLI processing keeps strict
    # input validation; a newly imported UI source is probed before submission.
    if not validate_inputs:
        return config
    if not config.source.is_file():
        raise ValueError("Исходное видео не найдено по source в конфиге")
    if config.source.suffix.lower() == ".insv":
        raise ValueError("Сначала экспортируйте плоский MP4 с выбранным ракурсом в Insta360 Studio; .insv не поддерживается")
    if config.source.suffix.lower() not in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".mts", ".m2ts", ".mxf"):
        raise ValueError("Нужен локальный медиафайл; плейлисты и исполняемые файлы не принимаются")
    if config.mode == "film" and not config.subtitles.file:
        raise ValueError("Режим film требует исходных SRT, ASS, VTT или извлечённой текстовой дорожки")
    for subtitle in (config.subtitles.file, config.subtitles.reference_file):
        if subtitle and not subtitle.is_file():
            raise ValueError("Файл субтитров не найден")
    if config.editing.mode == "manual" and not config.editing.episodes:
        raise ValueError("Для ручного отбора заполните editing.episodes")
    return config
