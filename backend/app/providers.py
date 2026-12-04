import re
from dataclasses import dataclass
from fastapi import HTTPException

from .config import TEXT_USES


class ProviderError(HTTPException):
    def __init__(self, status, provider, debug):
        super().__init__(status, f"{provider} 请求失败")
        self.debug = debug


def failure(provider, exc, cfg, fallback=502):
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "code", None)
    status = code if isinstance(code, int) and 400 <= code <= 599 else fallback
    headers = getattr(response, "headers", {})
    message = getattr(response, "text", "") or str(exc)

    def clean(value):
        value = str(value)
        for use in TEXT_USES:
            key = getattr(cfg, f"{use}_api_key").get_secret_value()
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


def sampling_capabilities(info):
    return {k: getattr(info, k, None) is not None for k in ("temperature", "top_p", "top_k")}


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
    if cfg.generation_protocol == "generate_content" and cfg.text_ready("generation"):
        try:
            with genai_client(cfg, "generation", timeout=15000) as client:
                count = client.models.count_tokens(model=cfg.generation_model.strip(), contents=task)
                if isinstance(count.total_tokens, int) and count.total_tokens > 0:
                    return count.total_tokens, "API"
        except Exception:
            pass  # Some gateways implement generateContent only.
    return estimate_request(task), "estimate"


def genai_client(cfg, use, timeout=180000):
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=getattr(cfg, f"{use}_api_key").get_secret_value(),
        http_options=types.HttpOptions(
            base_url=str(getattr(cfg, f"{use}_base_url")).rstrip("/"), timeout=timeout,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def generate_content(cfg, use, task, params, capabilities=None):
    from google.genai.errors import APIError

    model = getattr(cfg, f"{use}_model").strip()
    try:
        with genai_client(cfg, use) as client:
            if capabilities is not None or params.keys() & {"temperature", "top_p", "top_k"}:
                try:
                    info = client.models.get(model=model)
                except APIError as exc:
                    if exc.code not in {404, 405, 501}:
                        raise
                else:
                    supported = sampling_capabilities(info)
                    if capabilities is not None:
                        capabilities.update(supported)
                    params = {k: v for k, v in params.items() if supported.get(k, True)}
                    if info.max_temperature is not None and params.get("temperature", 0) > info.max_temperature:
                        raise ValueError("Temperature 超过模型支持范围")
            response = client.models.generate_content(model=model, contents=task, config=params)
            body = response.text
    except Exception as exc:
        raise failure(TEXT_USES[use], exc, cfg) from None
    usage = getattr(response, "usage_metadata", None)
    candidates = getattr(response, "candidates", None) or []
    reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    return GenerationResult(
        body or "",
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
    incomplete_reason: str | None = None


def sampling_parameters(cfg, use):
    keys = ("temperature", "top_p")
    if use == "generation" and cfg.generation_protocol == "generate_content":
        keys += ("top_k",)
    return {k: value for k in keys if (value := getattr(cfg, f"{use}_{k}")) is not None}


def require_connection(cfg, use):
    if not cfg.text_ready(use):
        raise HTTPException(409, f"请在工作室设置中填写{TEXT_USES[use]}的 API Key、Base URL 和模型名称")


def generate(cfg, task, capabilities=None):
    params = sampling_parameters(cfg, "generation")
    if cfg.generation_protocol == "chat_completions":
        if capabilities is not None:
            capabilities["top_k"] = False
        limit = cfg.generation_chat_token_limit
    else:
        limit = "max_output_tokens"
    params[limit] = cfg.generation_max_output_tokens
    result = complete_text(cfg, "generation", task, params, capabilities)
    result.text = checked("" if result.finish_reason == "refusal" else result.text, "文本生成 API")
    return result


def summarize(cfg, task, *, use="summary"):
    if use == "feedback":
        limit = "max_output_tokens" if cfg.feedback_protocol == "generate_content" else cfg.feedback_chat_token_limit
        return analysis_result(complete_text(cfg, use, task, {limit: cfg.feedback_max_output_tokens}))
    result = analysis_result(complete_text(cfg, "summary", task, sampling_parameters(cfg, "summary")))
    if result.incomplete_reason:
        detail = f"总结未完整返回（{result.incomplete_reason}），可以重试"
        if result.total_tokens is not None:
            detail += f"。本次 API 已用 {result.total_tokens} Token"
        raise HTTPException(502, detail)
    result.text = result.text.strip()
    return result


def analyze_feedback(cfg, task):
    return summarize(cfg, task, use="feedback")


def complete_text(cfg, use, task, params, capabilities=None):
    require_connection(cfg, use)
    if getattr(cfg, f"{use}_protocol") == "chat_completions":
        return chat_completion(cfg, use, task, params)
    return generate_content(cfg, use, task, params, capabilities)


def analysis_result(result):
    return SummaryResult(
        result.text, result.prompt_token_count, result.candidates_token_count,
        result.total_token_count, result.thoughts_token_count,
        result.finish_reason if (result.finish_reason or "").lower() != "stop" else None,
    )


def chat_completion(cfg, use, task, params):
    from openai import OpenAI

    try:
        with OpenAI(
            api_key=getattr(cfg, f"{use}_api_key").get_secret_value(),
            base_url=str(getattr(cfg, f"{use}_base_url")),
            timeout=180, max_retries=0,
        ) as client:
            res = client.chat.completions.create(
                model=getattr(cfg, f"{use}_model").strip(),
                messages=[{"role": "user", "content": task}],
                **params,
            )
            choice = res.choices[0]
            body = choice.message.content
    except Exception as exc:
        raise failure(TEXT_USES[use], exc, cfg) from None
    usage = res.usage
    refusal = getattr(choice.message, "refusal", None)
    return GenerationResult(
        body or refusal or "",
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
        getattr(usage, "total_tokens", None),
        getattr(getattr(usage, "completion_tokens_details", None), "reasoning_tokens", None),
        "refusal" if refusal else choice.finish_reason,
    )


def checked(body, provider):
    if not body or not body.strip():
        raise HTTPException(502, f"{provider} 未返回文本，可以重试")
    return body.strip()
