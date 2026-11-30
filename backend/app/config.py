from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / "backend/.env"
DEFAULTS = ROOT / "backend/.env.example"
config_lock = RLock()


def atomic_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = NamedTemporaryFile(
        "w", dir=path.parent, prefix=path.name + ".", encoding="utf-8", delete=False
    )
    tmp = Path(f.name)
    try:
        with f:
            f.write(text)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_model: str = Field(default="", max_length=200)
    generation_base_url: HttpUrl
    summary_model: str = Field(max_length=200)
    summary_base_url: HttpUrl
    embedding_model: str = Field(min_length=1, max_length=512)
    embedding_device: str = Field(pattern=r"^(cpu|cuda(:\d+)?)$")
    embedding_provider: Literal["sentence_transformer", "ollama"] = "sentence_transformer"
    ollama_base_url: HttpUrl = HttpUrl("http://127.0.0.1:11434")
    recent_turns: int = Field(default=3, ge=0, le=100)
    restrict_manual_settings_by_turn: bool = True
    generation_max_output_tokens: int = Field(default=4096, ge=1, le=65536)
    generation_temperature: float | None = Field(default=None, ge=0, le=2)
    generation_top_p: float | None = Field(default=None, ge=0, le=1)
    generation_top_k: int | None = Field(default=None, ge=1)
    summary_temperature: float | None = Field(default=None, ge=0, le=2)
    summary_top_p: float | None = Field(default=None, gt=0, le=1)
    auto_summary: bool
    summary_interval: int = Field(ge=1, le=1000)
    summary_input_budget: int = Field(default=12000, ge=500, le=500000)
    token_budget: int = Field(12000, ge=500, le=500000)
    data_dir: str = Field(min_length=1, max_length=512)


class Config(Options):
    generation_api_key: SecretStr = SecretStr("")
    summary_api_key: SecretStr = SecretStr("")

    @property
    def projects(self):
        return (ROOT / self.data_dir / "projects").resolve()


class PublicConfig(Options):
    warning: str = ""
    generation_configured: bool
    summary_configured: bool


def config():
    values = dotenv_values(DEFAULTS, interpolate=False)
    local = dotenv_values(ENV, interpolate=False)
    for old, new in (("GEMINI_", "GENERATION_"), ("DEEPSEEK_", "SUMMARY_")):
        for suffix in ("MODEL", "API_KEY", "BASE_URL"):
            if old + suffix in local:
                local.setdefault(new + suffix, local[old + suffix])
    values.update(local)
    return Config.model_validate(
        {k.lower(): v or "" for k, v in values.items() if k.lower() in Config.model_fields}
    )


def public(c: Config):
    return PublicConfig(
        **c.model_dump(exclude={"generation_api_key", "summary_api_key"}),
        generation_configured=bool(c.generation_api_key.get_secret_value()),
        summary_configured=bool(c.summary_api_key.get_secret_value()),
    )


def save_config(incoming: Config):
    with config_lock:
        old = config()
        values = incoming.model_dump(mode="json")
        for key in ("generation_api_key", "summary_api_key"):
            values[key] = (
                getattr(incoming, key).get_secret_value() or getattr(old, key).get_secret_value()
            )

        def quote(value):
            return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

        atomic_text(
            ENV, "".join(f"{k.upper()}={quote(v)}\n" for k, v in values.items() if v is not None)
        )
        return public(config())
