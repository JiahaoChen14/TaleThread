import re
from dataclasses import dataclass
from fastapi import HTTPException


class ProviderError(HTTPException):
    def __init__(self, status, provider, debug):
        super().__init__(status, f"{provider} 请求失败")
        self.debug = debug


def failure(provider, exc, cfg, fallback=502):
    import re

    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "code", None)
    status = code if isinstance(code, int) and 400 <= code <= 599 else fallback
    headers = getattr(response, "headers", {})
    message = getattr(response, "text", "") or str(exc)

    def clean(value):
        value = str(value)
        for secret in (cfg.generation_api_key, cfg.summary_api_key):
            key = secret.get_secret_value()
            if key:
                value = value.replace(key, "[redacted]")
        value = re.sub(r"(?i)(?:basic|digest)\s+[^,\r\n\"']+", "[redacted]", value)
        value = re.sub(r"(?i)bearer\s+[^\s,;\"']+", "Bearer [redacted]", value)
        value = re.sub(
            r"(?i)(authorization|api[_-]?key|access_token|x-goog-api-key)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?[^\"'\s&,}]+",
            r"\1=[redacted]",
            value,
        )
        value = re.sub(r"(?i)([?&](?:key|token|secret|signature)=)[^&#\s]+", r"\1[redacted]", value)
        return re.sub(r"(https?://)[^/\s@]+@", r"\1[redacted]@", value)[:2000]

    try:
        payload = response.json() if response is not None else {}
    except ValueError:
        payload = {}
    error = payload.get("error", {}) if isinstance(payload, dict) else {}
    kind = (
        error.get("status") or error.get("type") or error.get("code")
        if isinstance(error, dict)
        else ""
    )
    return ProviderError(
        status,
        provider,
        dict(
            provider=provider,
            status_code=code,
            error_type=clean(kind or type(exc).__name__),
            message=clean(message),
            request_id=clean(headers.get("x-request-id") or headers.get("x-goog-request-id") or ""),
        ),
    )


def gemini_capabilities(info):
    return {k: getattr(info, k, None) is not None for k in ("temperature", "top_p", "top_k")}


def summary_parameters(cfg):
    model = cfg.summary_model.lower()
    # Current first-party models default to thinking mode. Retain that default.
    if model == "deepseek-flash":
        if cfg.summary_top_p is not None and cfg.summary_top_p < 0.95:
            raise HTTPException(422, "deepseek-flash 的思考模式需要 Top P 至少为 0.95")
        keys = ("top_p",)
    elif model in {"deepseek-reasoner", "deepseek-v4-pro"}:
        keys = ()
    else:
        keys = ("temperature", "top_p")
    return {
        k: getattr(cfg, "summary_" + k) for k in keys if getattr(cfg, "summary_" + k) is not None
    }


@dataclass
class GenerationResult:
    text: str
    prompt_token_count: int | None = None
    candidates_token_count: int | None = None
    total_token_count: int | None = None
    thoughts_token_count: int | None = None
    finish_reason: str | None = None


_TOKEN_RUN = re.compile(r"[A-Za-z]+|[0-9]+|[^\S\n]+|\n+|.", re.DOTALL)


def estimate_tokens(text):
    """Approximate text pieces without loading a model-specific vocabulary."""
    total = 0
    for match in _TOKEN_RUN.finditer(text):
        run = match[0]
        first = run[0]
        if first.isascii() and first.isalpha():
            total += (len(run) + 3) // 4
        elif first.isascii() and first.isdigit():
            total += (len(run) + 2) // 3
        elif first.isspace():
            # Ordinary spaces often belong to the following word.
            total += len(run) if first == "\n" else len(run) // 4
        else:
            total += 2 if ord(first) > 0xFFFF else 1
    return max(int(bool(text)), total)


def estimate_request(task):
    return estimate_tokens(task) + 8


def count_tokens(cfg, task):
    if cfg.generation_model and cfg.generation_api_key.get_secret_value():
        try:
            with gemini_client(cfg, timeout=15000) as client:
                count = client.models.count_tokens(model=cfg.generation_model, contents=task)
                if isinstance(count.total_tokens, int) and count.total_tokens > 0:
                    return count.total_tokens, "API"
        except Exception:
            pass  # Some gateways implement generateContent only.
    return estimate_request(task), "estimate"


def gemini_client(cfg, timeout=180000):
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=cfg.generation_api_key.get_secret_value(),
        http_options=types.HttpOptions(
            base_url=str(cfg.generation_base_url).rstrip("/"), timeout=timeout
        ),
    )


def generate(cfg, task, capabilities=None):
    key = cfg.generation_api_key.get_secret_value()
    if not key or not cfg.generation_model:
        raise HTTPException(409, "请先在设置中填写 文本生成 API 密钥和模型名称")
    try:
        with gemini_client(cfg) as client:
            params = {
                k: getattr(cfg, "generation_" + k)
                for k in ("temperature", "top_p", "top_k")
                if getattr(cfg, "generation_" + k) is not None
            }
            info = client.models.get(model=cfg.generation_model)
            supported = gemini_capabilities(info)
            if capabilities is not None:
                capabilities.update(supported)
            if params:
                params = {k: v for k, v in params.items() if supported[k]}
                if params.get("temperature", 0) > (info.max_temperature or 2):
                    raise ValueError("Temperature 超过模型支持范围")
            params["max_output_tokens"] = cfg.generation_max_output_tokens
            response = client.models.generate_content(
                model=cfg.generation_model, contents=task, config=params
            )
            body = response.text
    except Exception as exc:
        raise failure("gemini", exc, cfg) from None
    usage = getattr(response, "usage_metadata", None)
    candidates = getattr(response, "candidates", None) or []
    reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    return GenerationResult(
        checked(body, "文本生成 API"),
        **{
            key: getattr(usage, key, None)
            for key in (
                "prompt_token_count",
                "candidates_token_count",
                "total_token_count",
                "thoughts_token_count",
            )
        },
        finish_reason=getattr(reason, "value", reason),
    )


@dataclass
class SummaryResult:
    text: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None


def summarize(cfg, task):
    from openai import OpenAI

    key = cfg.summary_api_key.get_secret_value()
    if not key or not cfg.summary_model:
        raise HTTPException(409, "请先在设置中填写 文本总结 API 密钥和模型名称")
    params = summary_parameters(cfg)
    try:
        with OpenAI(
            api_key=key, base_url=str(cfg.summary_base_url), timeout=180, max_retries=0
        ) as client:
            if cfg.summary_model not in {m.id for m in client.models.list()}:
                raise ValueError("模型未出现在此账户可用模型列表")
            res = client.chat.completions.create(
                model=cfg.summary_model,
                messages=[{"role": "user", "content": task}],
                **params,
            )
            choice = res.choices[0]
            body = choice.message.content
    except Exception as exc:
        raise failure("deepseek", exc, cfg) from None
    usage = res.usage
    if choice.finish_reason not in (None, "stop") or getattr(choice.message, "refusal", None):
        detail = f"总结未完整返回（{choice.finish_reason or 'refusal'}），可以重试"
        if usage is not None and usage.total_tokens is not None:
            detail += f"。本次 API 已用 {usage.total_tokens} Token"
        raise HTTPException(502, detail)
    return SummaryResult(
        (body or "").strip(),
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
        getattr(usage, "total_tokens", None),
        getattr(getattr(usage, "completion_tokens_details", None), "reasoning_tokens", None),
    )


def checked(body, provider):
    if not body or not body.strip():
        raise HTTPException(502, f"{provider} 未返回文本，可以重试")
    return body.strip()
