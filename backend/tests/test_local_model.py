"""Opt-in offline integration test. Requires the configured model in local cache."""

import os
import pytest
from app import rag
from test_writing import create


@pytest.mark.skipif(
    os.getenv("TALETHREAD_TEST_LOCAL_MODEL") != "1", reason="requires cached local embedding weights"
)
def test_cpu_chinese_retrieval(client, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    key = "memory/events/河港.md"
    client.put(
        "/api/memory/files/" + key,
        json={"content": "## 夜渡\n夏柔夜里乘船从灯塔下离港。\n\n## 早餐\n早餐吃了包子。"},
    ).raise_for_status()
    state = client.post("/api/rag/rebuild")
    assert state.is_success, state.text
    hit = client.post("/api/rag/search", json={"query": "谁夜里乘船离开港口？", "limit": 1}).json()[0]
    assert hit["source_file"] == key and "夏柔" in hit["text"]
    assert "检索记忆" in create(client, "她想起灯塔与海港")["versions"][0]["context_snapshot"]
