"""Chọn nhà cung cấp LLM và adapter DeepSeek.

LLM_PROVIDER = auto | deepseek | anthropic | offline
  auto: có DEEPSEEK_API_KEY → DeepSeek; có ANTHROPIC_API_KEY → Claude; không có key → báo lỗi.
  offline (theo luật regex, cho test) chỉ chạy khi được đặt rõ ràng, không bao giờ tự chuyển sang.

DeepSeek dùng API kiểu OpenAI Chat Completions (function calling). Adapter dưới đây chuyển đổi
qua lại với định dạng message/tool_use mà vòng lặp agent đang dùng, nên runner không phải đổi gì.
"""
from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

from .jev import make_jev
from .offline import RuleBasedLLM


class LLMError(RuntimeError):
    pass


def _get(b, k, default=None):
    return b.get(k, default) if isinstance(b, dict) else getattr(b, k, default)


def to_openai_messages(system: str, messages: list) -> list:
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        role, content = m["role"], m["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":
            texts = [_get(b, "text", "") for b in content if _get(b, "type") == "text"]
            calls = [dict(id=_get(b, "id"), type="function",
                          function=dict(name=_get(b, "name"), arguments=json.dumps(_get(b, "input") or {},
                                                                                   ensure_ascii=False)))
                     for b in content if _get(b, "type") == "tool_use"]
            msg = {"role": "assistant", "content": "\n".join(t for t in texts if t) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            for b in content:
                t = _get(b, "type")
                if t == "tool_result":
                    c = _get(b, "content")
                    out.append({"role": "tool", "tool_call_id": _get(b, "tool_use_id"),
                                "content": c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)})
                elif t == "text":
                    out.append({"role": "user", "content": _get(b, "text")})
    return out


def to_openai_tools(tools: list) -> list:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t["input_schema"]}} for t in tools]


def from_openai_response(data: dict, model: str):
    choice = data["choices"][0]
    msg = choice["message"]
    blocks = []
    if msg.get("content"):
        blocks.append(SimpleNamespace(type="text", text=msg["content"]))
    for tc in msg.get("tool_calls") or []:
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_invalid_json": tc["function"].get("arguments")}
        blocks.append(SimpleNamespace(type="tool_use", id=tc["id"], name=tc["function"]["name"], input=args))
    fr = choice.get("finish_reason")
    stop = "tool_use" if msg.get("tool_calls") else ("max_tokens" if fr == "length" else "end_turn")
    u = data.get("usage") or {}
    usage = SimpleNamespace(input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0))
    return SimpleNamespace(content=blocks or [SimpleNamespace(type="text", text="")], stop_reason=stop,
                           usage=usage, model=data.get("model", model))


class DeepSeekClient:
    """Client tương thích `client.messages.create(...)` của runner, gọi DeepSeek Chat Completions."""

    name = "deepseek"

    def __init__(self, api_key: str | None = None, base_url: str | None = None, model: str | None = None,
                 timeout: float = 120, max_retries: int = 2, session=None):
        self.api_key = api_key or os.getenv("DEEPSEEK_API_KEY")
        if not self.api_key:
            raise LLMError("Thiếu DEEPSEEK_API_KEY")
        self.base_url = (base_url or os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        self.model = model or os.getenv("DEEPSEEK_MODEL") or "deepseek-flash"
        self.timeout = timeout
        self.max_retries = max_retries
        if session is None:
            import requests

            session = requests.Session()
        self.session = session
        self.messages = self

    def create(self, *, model=None, max_tokens=4096, system="", tools=None, messages=None, timeout=None, **_):
        payload = {
            "model": self.model,
            "messages": to_openai_messages(system, messages or []),
            "max_tokens": min(int(max_tokens), 8192),
            "temperature": 0.2,
            # thinking bật mặc định và bắt buộc gửi lại reasoning_content khi có tool (nếu không: HTTP 400)
            "thinking": {"type": "disabled"},
        }
        if tools:
            payload["tools"] = to_openai_tools(tools)
            payload["tool_choice"] = "auto"
        last = None
        for attempt in range(self.max_retries + 1):
            try:
                r = self.session.post(f"{self.base_url}/chat/completions", json=payload, timeout=min(self.timeout, timeout or self.timeout),
                                      headers={"Authorization": f"Bearer {self.api_key}",
                                               "Content-Type": "application/json"})
                if r.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"DeepSeek HTTP {r.status_code}: {r.text[:300]}")
                return from_openai_response(r.json(), self.model)
            except LLMError:
                raise
            except Exception as e:  # lỗi mạng → thử lại
                last = e
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
        raise LLMError(f"DeepSeek không phản hồi: {last!r}")


def provider_name() -> str:
    p = (os.getenv("LLM_PROVIDER") or "auto").lower()
    if p == "auto":
        if os.getenv("DEEPSEEK_API_KEY"):
            return "deepseek"
        if os.getenv("ANTHROPIC_API_KEY"):
            return "anthropic"
        return "none"
    return p


def ai_stack() -> str:
    """Tên cấu hình AI đang chạy, vd 'deepseek_jev' – để hiển thị và đặt tên file kết quả."""
    return provider_name() + ("_jev" if make_jev() else "")


def make_client(provider: str | None = None):
    p = (provider or provider_name()).lower()
    if p == "deepseek":
        return DeepSeekClient()
    if p == "anthropic":
        import anthropic

        return anthropic.Anthropic()
    if p == "offline":
        return RuleBasedLLM()
    if p == "none":
        raise LLMError("Chưa cấu hình LLM: cần DEEPSEEK_API_KEY hoặc ANTHROPIC_API_KEY")
    raise LLMError(f"LLM_PROVIDER='{p}' không hợp lệ (auto | deepseek | anthropic | offline)")
