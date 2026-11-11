"""Vòng lặp agent (Claude API tool use) + fallback khi LLM lỗi."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .guardrails import collect_numbers, verify_numbers
from .offline import RuleBasedLLM
from .prompts import render_system
from .tools import TOOL_SCHEMAS, AgentToolkit

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class AgentResult:
    text: str
    tool_calls: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    unverified_numbers: list = field(default_factory=list)
    used_fallback: bool = False
    stop_reason: str | None = None
    model: str | None = None
    steps: int = 0
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    hit_step_limit: bool = False


def make_client(provider: str | None = None):
    """Chọn LLM theo LLM_PROVIDER (auto: DeepSeek → Claude → offline theo luật)."""
    from .llm_clients import make_client as _mk

    return _mk(provider)


def _blocks_to_params(content) -> list:
    """Chuyển content block của SDK về dict để lưu lịch sử hội thoại (giữ nguyên thinking blocks)."""
    out = []
    for b in content:
        if isinstance(b, dict):
            out.append(b)
        elif hasattr(b, "model_dump"):
            out.append(b.model_dump(exclude_none=True))
        else:
            out.append(b)
    return out


class InventoryAgent:
    def __init__(self, toolkit: AgentToolkit, client=None, model: str | None = None, effort: str | None = None,
                 max_steps: int | None = None):
        s = toolkit.service.settings
        self.toolkit = toolkit
        self.client = client if client is not None else make_client()
        self.model = model or s.anthropic_model
        self.effort = effort or s.agent_effort
        self.max_steps = max_steps or s.agent_max_steps
        self.offline = isinstance(self.client, RuleBasedLLM)

    def _system(self) -> str:
        svc = self.toolkit.service
        return render_system(svc.settings.store_name, svc.today, svc.as_of)

    def _create(self, messages):
        kwargs = dict(model=self.model, max_tokens=16000, system=self._system(), tools=TOOL_SCHEMAS,
                      messages=messages)
        if self.offline or not hasattr(self.client, "beta"):
            return self.client.messages.create(**kwargs)
        import anthropic

        try:
            # fallbacks="default": server tự chuyển model khi bị từ chối bởi safety classifier
            return self.client.beta.messages.create(
                **kwargs, betas=[FALLBACK_BETA],
                extra_body={"fallbacks": "default", "output_config": {"effort": self.effort}},
            )
        except anthropic.BadRequestError:
            return self.client.messages.create(**kwargs, extra_body={"output_config": {"effort": self.effort}})

    def _fallback(self, reason: str, messages, stats: dict | None = None) -> AgentResult:
        svc = self.toolkit.service
        text = (f"(Trợ lý AI tạm thời không phản hồi: {reason}. Gửi bảng đề xuất dạng thô.)\n" + svc.raw_summary())
        svc.log(self.toolkit.run_id, "llm_fallback", None, None, {"reason": reason})
        return AgentResult(text=text, tool_calls=self.toolkit.calls, messages=messages, used_fallback=True,
                           stop_reason="fallback", model=None, **(stats or {}))

    def run(self, user_message: str, history: list | None = None) -> AgentResult:
        import time

        t0 = time.time()
        messages = list(history or []) + [{"role": "user", "content": user_message}]
        svc = self.toolkit.service
        svc.log(self.toolkit.run_id, "user_message", None, {"text": user_message})
        resp = None
        stats = dict(steps=0, input_tokens=0, output_tokens=0)
        for _ in range(self.max_steps):
            try:
                resp = self._create(messages)
            except Exception as e:  # LLM lỗi → vẫn gửi bảng đề xuất thô
                return self._fallback(repr(e)[:200], messages, {**stats, "latency_s": time.time() - t0})
            stats["steps"] += 1
            u = getattr(resp, "usage", None)
            stats["input_tokens"] += int(getattr(u, "input_tokens", 0) or 0)
            stats["output_tokens"] += int(getattr(u, "output_tokens", 0) or 0)
            if resp.stop_reason == "refusal":
                return self._fallback("refusal", messages, {**stats, "latency_s": time.time() - t0})
            messages.append({"role": "assistant", "content": _blocks_to_params(resp.content)})
            if resp.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in resp.content if getattr(b, "type", None) == "tool_use"]
            if resp.stop_reason != "tool_use" or not tool_uses:
                break
            results = []
            for tu in tool_uses:
                out, is_err = self.toolkit.dispatch(tu.name, tu.input)
                r = {"type": "tool_result", "tool_use_id": tu.id, "content": out}
                if is_err:
                    r["is_error"] = True
                results.append(r)
            messages.append({"role": "user", "content": results})
        else:
            return self._fallback("vượt số bước tối đa", messages,
                                  {**stats, "latency_s": time.time() - t0, "hit_step_limit": True})

        text = "\n".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text").strip()
        allowed = set(self.toolkit.seen_numbers)
        collect_numbers(user_message, allowed)
        bad = verify_numbers(text, allowed)
        if bad:
            text += "\n\n⚠ Hệ thống chưa đối chiếu được các số: " + ", ".join(bad) + " – vui lòng kiểm tra bảng chi tiết."
        svc.log(self.toolkit.run_id, "assistant_message", None, None, {"text": text, "unverified": bad})
        return AgentResult(text=text, tool_calls=self.toolkit.calls, messages=messages, unverified_numbers=bad,
                           stop_reason=resp.stop_reason, model=getattr(resp, "model", self.model),
                           latency_s=time.time() - t0, **stats)
