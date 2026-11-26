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


def generate(cfg, task, capabilities=None):
    from google import genai
    from google.genai import types

    key = cfg.generation_api_key.get_secret_value()
    if not key or not cfg.generation_model:
        raise HTTPException(409, "请先在设置中填写 文本生成 API 密钥和模型名称")
    try:
        with genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                base_url=str(cfg.generation_base_url).rstrip("/"), timeout=180000
            ),
        ) as client:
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
            response = client.models.generate_content(
                model=cfg.generation_model, contents=task, config=params
            )
            body = response.text
    except Exception as exc:
        raise failure("gemini", exc, cfg) from None
    return checked(body, "文本生成 API")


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
            body = res.choices[0].message.content
    except Exception as exc:
        raise failure("deepseek", exc, cfg) from None
    return checked(body, "文本总结 API")


def checked(body, provider):
    if not body or not body.strip():
        raise HTTPException(502, f"{provider} 未返回文本，可以重试")
    return body.strip()
