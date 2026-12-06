"""Vòng lặp agent (Claude API tool use) + fallback khi LLM lỗi."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .guardrails import collect_numbers, verify_numbers
from .offline import RuleBasedLLM
from .prompts import render_system
from .textutil import extract_numbers
from .tools import TOOL_SCHEMAS, AgentToolkit

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class AgentResult:
    text: str
    tool_calls: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    unverified_numbers: list = field(default_factory=list)
    unsupported_claims: list = field(default_factory=list)  # do Jev phát hiện
    proposals: list = field(default_factory=list)  # phiếu chờ người quản lý xác nhận
    used_fallback: bool = False
    stop_reason: str | None = None
    model: str | None = None
    steps: int = 0
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    hit_step_limit: bool = False


def make_client(provider: str | None = None):
    """Chọn LLM theo LLM_PROVIDER (auto: DeepSeek → Claude → báo lỗi nếu không có key)."""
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
        self.client_error = None
        if client is None:
            try:
                client = make_client()
            except Exception as e:  # thiếu key/sai provider → run() trả fallback nêu rõ lý do
                self.client_error = e
        self.client = client
        self.model = model or s.anthropic_model
        self.effort = effort or s.agent_effort
        self.max_steps = max_steps or s.agent_max_steps
        self.offline = isinstance(self.client, RuleBasedLLM)
        if self.offline:
            toolkit.jev = None  # chế độ luật phải xác định, không gọi mạng

    def _system(self) -> str:
        svc = self.toolkit.service
        return render_system(svc.settings.store_name, svc.today, svc.as_of)

    def _create(self, messages, timeout=None):
        if self.client_error:
            raise self.client_error
        kwargs = dict(model=self.model, max_tokens=16000, system=self._system(), tools=TOOL_SCHEMAS,
                      messages=messages)
        if timeout is not None:
            kwargs['timeout'] = timeout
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
        text = (f"⚠ Trợ lý AI không trả lời được: {reason}. "
                "Bạn vẫn có thể xem, sửa và duyệt đơn trên dashboard hoặc Telegram (/donhang).")
        svc.log(self.toolkit.run_id, "llm_fallback", None, None, {"reason": reason})
        return AgentResult(text=text, tool_calls=self.toolkit.calls, messages=messages, used_fallback=True,
                           proposals=self.toolkit.proposals, stop_reason="fallback", model=None, **(stats or {}))

    def _verified_history_numbers(self, history: list | None) -> set:
        """Số đã đối chiếu ở các lượt trước. Chỉ tin câu trả lời có trong audit log, không tin lịch sử do client gửi.

        shortcut: chỉ dò 50 câu trả lời gần nhất; cũ hơn thì số bị cảnh báo thừa, tăng giới hạn nếu cửa hàng chat nhiều.
        """
        said = {m["content"] for m in history or [] if m["role"] == "assistant" and isinstance(m["content"], str)}
        numbers = set()
        if not said:
            return numbers
        logs = self.toolkit.service.q("SELECT output_json FROM agent_logs WHERE step = 'assistant_message' "
                                      "ORDER BY id DESC LIMIT 50")["output_json"]
        for raw in logs:
            try:
                entry = json.loads(raw)
            except ValueError:  # log quá dài bị cắt
                continue
            if entry["text"] in said:
                for token, values in extract_numbers(entry["text"]):
                    if token not in entry["unverified"]:
                        numbers.update(values)
        return numbers

    def run(self, user_message: str, history: list | None = None) -> AgentResult:
        import time

        t0 = time.time()
        messages = list(history or []) + [{"role": "user", "content": user_message}]
        svc = self.toolkit.service
        svc.log(self.toolkit.run_id, "user_message", None, {"text": user_message})
        self.toolkit.begin(messages)
        resp = None
        stats = dict(steps=0, input_tokens=0, output_tokens=0)
        for _ in range(self.max_steps):
            remaining = svc.settings.agent_timeout_seconds - (time.time() - t0)
            if remaining <= 0:
                return self._fallback("vượt thời gian xử lý", messages, {**stats, 'latency_s': time.time() - t0})
            try:
                resp = self._create(messages, timeout=max(1, remaining / 3))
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
        allowed = self.toolkit.seen_numbers | self._verified_history_numbers(history)
        collect_numbers(user_message, allowed)
        bad = verify_numbers(text, allowed)
        claims = self.toolkit.unsupported_claims(text)
        if bad:
            text += "\n\n⚠ Hệ thống chưa đối chiếu được các số: " + ", ".join(bad) + " – vui lòng kiểm tra bảng chi tiết."
        if claims:
            text += "\n\n⚠ Câu trả lời này " + "; ".join(claims) + " – vui lòng kiểm tra lại trước khi quyết định."
        svc.log(self.toolkit.run_id, "assistant_message", None, None,
                {"text": text, "unverified": bad, "unsupported_claims": claims})
        return AgentResult(text=text, tool_calls=self.toolkit.calls, messages=messages, unverified_numbers=bad,
                           unsupported_claims=claims, proposals=self.toolkit.proposals,
                           stop_reason=resp.stop_reason, model=getattr(resp, "model", self.model),
                           latency_s=time.time() - t0, **stats)
