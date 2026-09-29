from __future__ import annotations

from pathlib import Path
from typing import Literal
import re
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Export(Strict):
    width: Literal[1080] = 1080
    height: Literal[1920] = 1920
    fps: Literal[30] = 30
    duration: float = Field(30, ge=20, le=45)
    count: int = Field(3, ge=1, le=10)
    crf: int = Field(18, ge=10, le=28)
    encoder: Literal["libx264"] = "libx264"


class SafeZone(Strict):
    top: int = Field(150, ge=150)
    bottom: int = Field(250, ge=250)
    side: int = Field(80, ge=40, le=160)


class Campaign(Strict):
    placement: Literal["middle", "end", "both"] = "middle"
    duration: float = Field(4.5, ge=4, le=5)
    start: float = Field(15, ge=15, le=16)
    offer: str = "Оплата нейросетей рублями"
    full_offer: str = "Оплата нейросетей рублями: ChatGPT Plus, Claude Pro и др."
    brand: str = "Картон"
    cta: str = "Подробнее →"
    advertiser: str = ""
    advertiser_url: str = ""
    claims_confirmed: bool = False
    brand_confirmed: bool = False
    logo: Path | None = None
    template: Literal["card", "editorial", "action"] = "card"
    accent: str = "#DEDEDE"

    @model_validator(mode="after")
    def valid(self):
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
    ollama_url: Literal["http://127.0.0.1:11434"] = "http://127.0.0.1:11434"
    num_ctx: int = Field(4096, ge=2048, le=8192)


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


class Config(Strict):
    source: Path
    work_dir: Path = Path(".")
    export: Export = Field(default_factory=Export)
    safe_zone: SafeZone = Field(default_factory=SafeZone)
    campaign: Campaign = Field(default_factory=Campaign)
    models: Models = Field(default_factory=Models)
    music: Music = Field(default_factory=Music)
    font: Path = Path("C:/Windows/Fonts/arial.ttf")
    font_bold: Path = Path("C:/Windows/Fonts/arialbd.ttf")
    seed: int = 38
    masks_file: Path | None = None
    editorial_file: Path | None = None
    content_profile: Literal["screen", "speech", "action", "math", "general"] = "general"

    @model_validator(mode="after")
    def timing(self):
        if self.campaign.placement in ("middle", "both"):
            if self.export.duration < self.campaign.start + self.campaign.duration + 3:
                raise ValueError("После рекламы нужны отдельные 3 секунды CTA; увеличьте duration")
        if self.campaign.placement == "both" and self.export.duration - self.campaign.duration < self.campaign.start + self.campaign.duration:
            raise ValueError("Средняя и финальная реклама пересекаются")
        return self

    def publication_errors(self) -> list[str]:
        c = self.campaign
        errors = []
        if not c.advertiser.strip() or c.advertiser.strip().lower() in ("todo", "test", "рекламодатель"):
            errors.append("Не заполнены сведения о рекламодателе")
        if not c.claims_confirmed:
            errors.append("Рекламный оффер не подтверждён")
        if not c.brand_confirmed or not c.logo or not c.logo.is_file():
            errors.append("Нет подтверждённых бренд-ассетов")
        if self.music.backend == "library" and (not self.music.rights_confirmed or not self.music.license_reference.strip()):
            errors.append("Не подтверждены права на музыку")
        return errors


def load_config(path: Path) -> Config:
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    config = Config.model_validate(data)
    base = path.resolve().parent
    for obj, names in ((config, ("source", "work_dir", "font", "font_bold", "masks_file", "editorial_file")),
                       (config.models, ("whisper_dir",)), (config.music, ("track", "model_dir", "python")),
                       (config.campaign, ("logo",))):
        for name in names:
            val = getattr(obj, name)
            if val is not None and not val.is_absolute():
                setattr(obj, name, (base / val).resolve())
    if not config.source.is_file():
        raise ValueError("Исходное видео не найдено по source в конфиге")
    if config.source.suffix.lower() == ".insv":
        raise ValueError("Сначала экспортируйте плоский MP4 с выбранным ракурсом в Insta360 Studio; .insv не поддерживается")
    return config
