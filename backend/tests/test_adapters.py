import json
import pytest
from fastapi import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from app import config as settings, providers
from app.config import Config, config


def test_official_sdks_against_local_http_stub(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ENV", tmp_path / ".env")
    received = []
    credentials = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.endswith(("/models", "/models/feedback-unit")):
                self.send_error(404)
                return
            model = {
                "name": "models/unit",
                "temperature": 1,
                "maxTemperature": 2,
                "topP": 1,
                "topK": 40,
            }
            data = json.dumps(model).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, payload))
            credentials.append((self.headers.get("Authorization"), self.headers.get("x-goog-api-key")))
            if self.path.endswith(":countTokens"):
                body = (
                    {"totalTokens": 73}
                    if payload["contents"][0]["parts"][0]["text"] == "测试粗纲"
                    else {}
                )
            elif self.path.endswith(":generateContent"):
                body = {
                    "usageMetadata": {
                        "promptTokenCount": 73,
                        "candidatesTokenCount": 6,
                        "totalTokenCount": 80,
                        "thoughtsTokenCount": 1,
                    },
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [{"text": "本地测试正文"}]},
                            "finishReason": "STOP",
                        }
                    ],
                }
                if payload["contents"][0]["parts"][0]["text"] == "可选统计":
                    del body["usageMetadata"]
                    del body["candidates"][0]["finishReason"]
            else:
                body = {
                    "id": "local-test",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "unit",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "本地测试总结"},
                            "finish_reason": "stop",
                        }
                    ],
                }
                task = payload["messages"][0]["content"]
                if task != "缺少用量":
                    body["usage"] = {
                        "prompt_tokens": 92,
                        "completion_tokens": 24,
                        "total_tokens": 116,
                        "completion_tokens_details": {"reasoning_tokens": 20},
                    }
                if task == "截断":
                    body["choices"][0]["finish_reason"] = "length"
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            cfg = Config.model_validate(
                {
                    **config().model_dump(),
                    "generation_base_url": base + "/generation",
                    "generation_protocol": "generate_content",
                    "summary_base_url": base + "/summary/v1",
                    "feedback_base_url": base + "/feedback/v1",
                    "generation_model": "unit",
                    "summary_model": "unit",
                    "feedback_model": "feedback-unit",
                    "feedback_max_output_tokens": 1234,
                    "generation_temperature": 0.5,
                    "generation_top_p": 0.9,
                    "generation_top_k": 6,
                    "summary_temperature": 0.3,
                    "summary_top_p": 0.8,
                    "generation_api_key": "generation-key",
                    "summary_api_key": "summary-key",
                    "feedback_api_key": "feedback-key",
                }
            )
            generated = providers.generate(cfg, "测试粗纲")
            assert generated == providers.GenerationResult("本地测试正文", 73, 6, 80, 1, "STOP")
            assert providers.summarize(cfg, "有效轮次") == providers.SummaryResult(
                "本地测试总结", 92, 24, 116, 20
            )
            assert received[0][1]["contents"][0]["parts"][0]["text"] == "测试粗纲"
            assert received[0][1]["generationConfig"] == {
                "temperature": 0.5,
                "topP": 0.9,
                "topK": 6,
                "maxOutputTokens": 4096,
            }
            assert received[1][1]["temperature"] == 0.3 and received[1][1]["top_p"] == 0.8
            assert "top_k" not in received[1][1] and "max_output_tokens" not in received[1][1]
            assert providers.count_tokens(cfg, "测试粗纲") == (73, "API")
            assert received[2][1]["contents"] == received[0][1]["contents"]
            assert providers.count_tokens(cfg, "不支持")[1] == "estimate"
            assert received[1][1]["messages"][0]["content"] == "有效轮次"
            assert providers.generate(cfg, "可选统计") == providers.GenerationResult("本地测试正文")
            assert providers.summarize(cfg, "缺少用量") == providers.SummaryResult("本地测试总结")
            with pytest.raises(HTTPException, match="116 Token"):
                providers.summarize(cfg, "截断")
            result = providers.analyze_feedback(cfg, "截断")
            assert result == providers.SummaryResult("本地测试总结", 92, 24, 116, 20, "length")
            assert received[-1][1] == {
                "model": "feedback-unit", "messages": [{"role": "user", "content": "截断"}],
                "max_tokens": 1234,
            }
            assert received[-1][0] == "/feedback/v1/chat/completions"
            assert credentials[-1] == ("Bearer feedback-key", None)
            assert received[1][0] == "/summary/v1/chat/completions"
            assert credentials[1] == ("Bearer summary-key", None)

            cfg.generation_protocol = "chat_completions"
            cfg.generation_chat_token_limit = "max_completion_tokens"
            assert providers.generate(cfg, "截断") == providers.GenerationResult(
                "本地测试总结", 92, 24, 116, 20, "length"
            )
            assert received[-1] == ("/generation/chat/completions", {
                "model": "unit", "messages": [{"role": "user", "content": "截断"}],
                "temperature": 0.5, "top_p": 0.9, "max_completion_tokens": 4096,
            })
            assert credentials[-1] == ("Bearer generation-key", None)
            assert providers.count_tokens(cfg, "截断")[1] == "estimate"

            cfg.summary_protocol = cfg.feedback_protocol = "generate_content"
            assert providers.summarize(cfg, "有效轮次") == providers.SummaryResult("本地测试正文", 73, 6, 80, 1)
            assert providers.analyze_feedback(cfg, "测试修改") == providers.SummaryResult("本地测试正文", 73, 6, 80, 1)
            assert received[-2][0].endswith("/models/unit:generateContent")
            assert received[-1][0].endswith("/models/feedback-unit:generateContent")
            assert received[-1][1]["generationConfig"] == {"maxOutputTokens": 1234}
            assert credentials[-2:] == [(None, "summary-key"), (None, "feedback-key")]

            cfg.generation_protocol = "generate_content"
            cfg.generation_model = "feedback-unit"
            capabilities = {}
            assert providers.generate(cfg, "网关能力", capabilities).text == "本地测试正文"
            assert not capabilities and received[-1][1]["generationConfig"]["topK"] == 6
        finally:
            server.shutdown()
            thread.join()


def test_legacy_settings_migrate_to_independent_connections(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(settings, "ENV", env)
    empty = config()
    assert all(not getattr(empty, f"{use}_model") and not getattr(empty, f"{use}_base_url")
               for use in settings.TEXT_USES)
    env.write_text(
        "GEMINI_MODEL=old-generation\nGEMINI_API_KEY=first-key\n"
        "DEEPSEEK_MODEL=old-summary\nDEEPSEEK_BASE_URL=http://127.0.0.1:9001/v1\n"
        "DEEPSEEK_API_KEY=old-shared-key\nFEEDBACK_MODEL=old-feedback\n", encoding="utf-8",
    )
    original = config()
    assert original.generation_protocol == "generate_content" and original.text_ready("generation")
    assert original.feedback_base_url == original.summary_base_url
    assert original.feedback_api_key == original.summary_api_key

    payload = settings.public(original).model_dump(exclude={
        "generation_configured", "summary_configured", "feedback_configured", "warning",
    })
    payload.update(summary_api_key="second-key", summary_base_url="http://127.0.0.1:9002/v1")
    for field in ("feedback_base_url", "feedback_protocol", "generation_protocol"):
        del payload[field]  # A client using the previous settings schema can still save.
    saved = settings.save_config(Config.model_validate(payload))
    current = config()
    assert current.feedback_model == "old-feedback"
    assert current.feedback_base_url == original.summary_base_url != current.summary_base_url
    assert current.feedback_api_key == original.summary_api_key != current.summary_api_key
    assert saved.feedback_configured and "old-shared-key" not in saved.model_dump_json()
