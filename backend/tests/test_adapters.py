import json
import pytest
from fastapi import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from app import providers
from app.config import Config, config


def test_official_sdks_against_local_http_stub():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            model = {
                "name": "models/unit",
                "temperature": 1,
                "maxTemperature": 2,
                "topP": 1,
                "topK": 40,
            }
            body = (
                {"data": [{"id": "unit", "object": "model", "created": 0, "owned_by": "local"}]}
                if self.path.endswith("/models")
                else model
            )
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, payload))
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
                    "generation_base_url": base,
                    "summary_base_url": base,
                    "generation_model": "unit",
                    "summary_model": "unit",
                    "generation_temperature": 0.5,
                    "generation_top_p": 0.9,
                    "generation_top_k": 6,
                    "summary_temperature": 0.3,
                    "summary_top_p": 0.8,
                    "generation_api_key": "local-test",
                    "summary_api_key": "local-test",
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
        finally:
            server.shutdown()
            thread.join()
