from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / "backend/.env"
DEFAULTS = ROOT / "backend/.env.example"
config_lock = RLock()
TEXT_USES = {"generation": "文本生成", "summary": "剧情总结", "feedback": "反馈分析"}
TextProtocol = Literal["chat_completions", "generate_content"]
ChatTokenLimit = Literal["max_tokens", "max_completion_tokens"]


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
    generation_base_url: HttpUrl | None = None
    generation_protocol: TextProtocol = "chat_completions"
    generation_chat_token_limit: ChatTokenLimit = "max_tokens"
    summary_model: str = Field(default="", max_length=200)
    summary_base_url: HttpUrl | None = None
    summary_protocol: TextProtocol = "chat_completions"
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
    feedback_model: str = Field(default="", max_length=200)
    feedback_base_url: HttpUrl | None = None
    feedback_protocol: TextProtocol = "chat_completions"
    feedback_chat_token_limit: ChatTokenLimit = "max_tokens"
    feedback_token_budget: int = Field(default=16000, ge=500, le=500000)
    feedback_max_output_tokens: int = Field(default=4096, ge=1, le=65536)
    token_budget: int = Field(12000, ge=500, le=500000)
    data_dir: str = Field(min_length=1, max_length=512)

    @field_validator("generation_base_url", "summary_base_url", "feedback_base_url", mode="before")
    @classmethod
    def blank_url(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class Config(Options):
    generation_api_key: SecretStr = SecretStr("")
    summary_api_key: SecretStr = SecretStr("")
    feedback_api_key: SecretStr = SecretStr("")

    def text_ready(self, use):
        return bool(
            getattr(self, f"{use}_model").strip()
            and getattr(self, f"{use}_base_url")
            and getattr(self, f"{use}_api_key").get_secret_value()
        )

    @property
    def projects(self):
        return (ROOT / self.data_dir / "projects").resolve()


class PublicConfig(Options):
    warning: str = ""
    generation_configured: bool
    summary_configured: bool
    feedback_configured: bool


def config():
    values = dotenv_values(DEFAULTS, interpolate=False)
    local = dotenv_values(ENV, interpolate=False)
    for old, new in (("GEMINI_", "GENERATION_"), ("DEEPSEEK_", "SUMMARY_")):
        for suffix in ("MODEL", "API_KEY", "BASE_URL"):
            if old + suffix in local:
                local.setdefault(new + suffix, local[old + suffix])
    # Preserve the previous connection defaults for existing configurations only.
    if "GENERATION_PROTOCOL" not in local and any(
        local.get("GENERATION_" + field) for field in ("BASE_URL", "MODEL", "API_KEY")
    ):
        local["GENERATION_PROTOCOL"] = "generate_content"
        local.setdefault("GENERATION_BASE_URL", "https://generativelanguage.googleapis.com")
    if "SUMMARY_PROTOCOL" not in local and any(
        local.get("SUMMARY_" + field) for field in ("BASE_URL", "MODEL", "API_KEY")
    ):
        local.setdefault("SUMMARY_BASE_URL", "https://api.deepseek.com")
        local.setdefault("SUMMARY_MODEL", "deepseek-flash")
    if local.get("FEEDBACK_MODEL") and not any(
        "FEEDBACK_" + field in local for field in ("PROTOCOL", "BASE_URL", "API_KEY")
    ):
        for field in ("PROTOCOL", "BASE_URL", "API_KEY"):
            local["FEEDBACK_" + field] = local.get("SUMMARY_" + field, values.get("SUMMARY_" + field))
    values.update(local)
    return Config.model_validate(
        {k.lower(): v or "" for k, v in values.items() if k.lower() in Config.model_fields}
    )


def public(c: Config):
    configured = {
        f"{use}_configured": bool(getattr(c, f"{use}_api_key").get_secret_value())
        for use in TEXT_USES
    }
    return PublicConfig(
        **c.model_dump(exclude={f"{use}_api_key" for use in TEXT_USES}), **configured,
    )


def save_config(incoming: Config):
    with config_lock:
        old = config()
        values = incoming.model_dump(mode="json")
        old_values = old.model_dump(mode="json")
        for key in (
            "generation_protocol", "generation_chat_token_limit", "summary_protocol",
            "feedback_base_url", "feedback_protocol", "feedback_chat_token_limit",
        ):
            if key not in incoming.model_fields_set:
                values[key] = old_values[key]
        for use in TEXT_USES:
            key = f"{use}_api_key"
            values[key] = (
                getattr(incoming, key).get_secret_value() or getattr(old, key).get_secret_value()
            )

        def quote(value):
            return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

        atomic_text(
            ENV, "".join(f"{k.upper()}={quote(v)}\n" for k, v in values.items() if v is not None)
        )
        return public(config())
