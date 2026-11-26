from fastapi import HTTPException


def generate(cfg, task):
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
            response = client.models.generate_content(model=cfg.generation_model, contents=task)
            body = response.text
    except Exception:
        raise HTTPException(502, "文本生成 API 请求失败，请检查密钥、模型、网络和额度后重试") from None
    return checked(body, "文本生成 API")


def summarize(cfg, task):
    from openai import OpenAI

    key = cfg.summary_api_key.get_secret_value()
    if not key or not cfg.summary_model:
        raise HTTPException(409, "请先在设置中填写 文本总结 API 密钥和模型名称")
    try:
        with OpenAI(
            api_key=key, base_url=str(cfg.summary_base_url), timeout=180, max_retries=0
        ) as client:
            res = client.chat.completions.create(
                model=cfg.summary_model, messages=[{"role": "user", "content": task}]
            )
            body = res.choices[0].message.content
    except Exception:
        raise HTTPException(502, "文本总结 API 请求失败，请检查模型配置和网络后重试") from None
    return checked(body, "文本总结 API")


def checked(body, provider):
    if not body or not body.strip():
        raise HTTPException(502, f"{provider} 未返回文本，可以重试")
    return body.strip()
