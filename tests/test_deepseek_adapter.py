import json

import pytest

from src.agent.llm_clients import DeepSeekClient, LLMError, make_client, provider_name, to_openai_messages
from src.agent.offline import RuleBasedLLM
from src.agent.runner import InventoryAgent
from src.agent.tools import AgentToolkit


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._d


class FakeSession:
    """Giả lập DeepSeek: lượt 1 gọi tool get_inventory_status, lượt 2 trả lời dựa trên kết quả tool."""

    def __init__(self):
        self.payloads = []

    def post(self, url, json=None, headers=None, timeout=None):
        assert url.endswith("/chat/completions") and headers["Authorization"] == "Bearer sk-test"
        self.payloads.append(json)
        if len(self.payloads) == 1:
            return FakeResp({"model": "deepseek-chat", "choices": [{"finish_reason": "tool_calls", "message": {
                "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
                    "name": "get_inventory_status", "arguments": '{"only_at_risk": true}'}}]}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
        tool_msg = [m for m in json["messages"] if m["role"] == "tool"][0]
        n = len(__import__("json").loads(tool_msg["content"]))
        return FakeResp({"model": "deepseek-chat", "choices": [{"finish_reason": "stop", "message": {
            "content": f"Có {n} mặt hàng sắp hết."}}], "usage": {"prompt_tokens": 300, "completion_tokens": 15}})


def test_message_conversion():
    msgs = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": [{"type": "text", "text": "để tôi xem"},
                                              {"type": "tool_use", "id": "t1", "name": "x", "input": {"a": 1}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "{}"}]}]
    out = to_openai_messages("SYS", msgs)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "x", "arguments": '{"a": 1}'}
    assert out[3] == {"role": "tool", "tool_call_id": "t1", "content": "{}"}


def test_agent_loop_with_deepseek(service):
    sess = FakeSession()
    client = DeepSeekClient(api_key="sk-test", session=sess)
    res = InventoryAgent(AgentToolkit(service), client=client).run("Mặt hàng nào sắp hết?")
    assert [c["name"] for c in res.tool_calls] == ["get_inventory_status"]
    assert "mặt hàng sắp hết" in res.text
    assert res.input_tokens == 400 and res.output_tokens == 35 and res.steps == 2
    assert sess.payloads[0]["tools"][0]["type"] == "function"
    assert sess.payloads[0]["model"] == "deepseek-flash"
    assert all(p["thinking"] == {"type": "disabled"} for p in sess.payloads)


def test_deepseek_http_error_falls_back(service):
    class Bad:
        def post(self, *a, **k):
            return FakeResp({"error": "unauthorized"}, status=401)

    res = InventoryAgent(AgentToolkit(service), client=DeepSeekClient(api_key="sk-test", session=Bad())).run("hi")
    assert res.used_fallback


def test_provider_selection(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    assert provider_name() == "none"
    for provider in ("none", "claude"):  # thiếu key/gõ sai: báo lỗi, không âm thầm dùng regex
        with pytest.raises(LLMError):
            make_client(provider)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-x")
    assert provider_name() == "deepseek" and isinstance(make_client(), DeepSeekClient)
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    assert isinstance(make_client(), RuleBasedLLM)
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(LLMError):
        DeepSeekClient()
