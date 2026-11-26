import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from app import providers
from app.config import Config, config


def test_official_sdks_against_local_http_stub():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, payload))
            if self.path.endswith(":generateContent"):
                body = {
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [{"text": "本地测试正文"}]},
                            "finishReason": "STOP",
                        }
                    ]
                }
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
                    "generation_api_key": "local-test",
                    "summary_api_key": "local-test",
                }
            )
            assert providers.generate(cfg, "测试粗纲") == "本地测试正文"
            assert providers.summarize(cfg, "有效轮次") == "本地测试总结"
            assert received[0][1]["contents"][0]["parts"][0]["text"] == "测试粗纲"
            assert received[1][1]["messages"][0]["content"] == "有效轮次"
        finally:
            server.shutdown()
            thread.join()
