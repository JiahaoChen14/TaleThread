import pytest
from fastapi.testclient import TestClient
from app import config, providers
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"DATA_DIR='{tmp_path.as_posix()}'\nGENERATION_MODEL=mock\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV", env)
    monkeypatch.setattr(providers, "generate", lambda cfg, task: providers.GenerationResult("定稿 " + task.splitlines()[-1]))
    monkeypatch.setattr(providers, "summarize", lambda cfg, task: providers.SummaryResult("# 总结\n" + task))
    with TestClient(app) as c:
        yield c
