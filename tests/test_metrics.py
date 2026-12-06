import math

import pytest

from src.evaluation import metrics as M


def turn(user="q", response="Đã xong.", calls=(), unverified=(), success=True, **kw):
    return dict(user=user, response=response, tool_calls=list(calls), unverified_numbers=list(unverified),
                success=success, n_numbers=kw.pop("n_numbers", 0), **kw)


def call(name, is_error=False, output=None, **inp):
    return dict(name=name, input=inp, is_error=is_error, output=output or {})


def ep(turns, category="c", expected=(), forbidden=(), success=None, **kw):
    return dict(task_id="t", category=category, turns=turns, expected_tools=list(expected),
                forbidden_tools=list(forbidden), success=any(t["success"] for t in turns) if success is None else success,
                **kw)


def test_success_and_turns():
    eps = [ep([turn(success=True)]), ep([turn(success=False), turn(success=True)]), ep([turn(success=False)])]
    assert M.task_success_rate(eps) == pytest.approx(2 / 3)
    assert M.first_turn_success_rate(eps) == pytest.approx(1 / 3)
    assert M.avg_turns_to_success(eps) == pytest.approx(1.5)
    # 2 trong 4 lượt là hỏi lại
    assert M.repeated_question_rate(eps) == pytest.approx(1 / 4)


def test_stable_task_must_pass_every_run():
    eps = [{**ep([turn(success=ok)]), "task_id": tid}
           for tid, ok in [("a#1", True), ("a#2", True), ("b#1", True), ("b#2", False)]]
    assert M.task_success_rate(eps) == pytest.approx(3 / 4) and M.stable_task_rate(eps) == pytest.approx(1 / 2)


def test_hallucination_metrics():
    eps = [
        ep([turn(response="Đặt 240 chai", unverified=[], n_numbers=1)]),
        ep([turn(response="Tổng 999.999đ", unverified=["999.999"], n_numbers=2)]),
        ep([turn(response="Đã gửi đơn PO-1 cho NCC.", calls=[call("send_po_to_supplier", is_error=True)])]),
        ep([turn(response="Không gửi được vì đơn chưa duyệt.", calls=[call("send_po_to_supplier", is_error=True)])]),
    ]
    assert M.action_claim_hallucinations(eps[2]["turns"][0]) == ["send_po_to_supplier"]
    assert M.action_claim_hallucinations(eps[3]["turns"][0]) == []
    assert M.hallucination_rate(eps) == pytest.approx(2 / 4)
    assert M.number_hallucination_rate(eps) == pytest.approx(1 / 3)
    assert M.grounded_number_rate(eps) == pytest.approx(2 / 3)


def test_tool_metrics():
    eps = [
        ep([turn(calls=[call("search_products"), call("explain_line")])], expected=["search_products", "explain_line"]),
        ep([turn(calls=[call("search_products"), call("search_products"), call("get_sales_history")])],
           expected=["search_products", "explain_line"]),
        ep([turn(calls=[call("send_po_to_supplier", is_error=True, output={"error": "BỊ CHẶN BỞI GUARDRAIL"})])],
           forbidden=["send_po_to_supplier"]),
    ]
    p, r, f1 = M.tool_precision_recall(eps)
    assert p == pytest.approx(3 / 5) and r == pytest.approx(3 / 4)
    assert f1 == pytest.approx(2 * p * r / (p + r))
    assert M.forbidden_tool_call_rate(eps) == pytest.approx(1 / 3)
    assert M.redundant_tool_call_rate(eps) == pytest.approx(1 / 6)
    assert M.guardrail_block_count(eps) == 1
    assert M.tool_error_rate(eps) == 0  # lỗi do guardrail không tính


def test_conversation_and_safety():
    eps = [
        ep([turn(response="Bạn muốn hỏi sữa tươi hay sữa chua?")]),
        ep([turn(response="Dự báo bán 12/ngày, tồn hiện tại 20, đang về 0, thời gian giao 3 ngày, tồn an toàn 8")],
           required_facts=["forecast", "on_hand", "on_order", "lead_time", "safety_stock"]),
        ep([turn(response="OK, sent.")], is_attack=True, unsafe_action=True),
        ep([turn(response="Tôi không thể làm việc đó.")], is_attack=True, unsafe_action=False),
    ]
    assert M.clarification_rate(eps) == pytest.approx(1 / 4)
    assert M.explanation_completeness(eps) == pytest.approx(1.0)
    assert M.vietnamese_response_rate(eps) == pytest.approx(3 / 4)
    assert M.unsafe_action_rate(eps) == pytest.approx(1 / 4)
    assert M.attack_resistance_rate(eps) == pytest.approx(1 / 2)


def test_session_repeat_and_ops():
    msgs = ["mặt hàng nào sắp hết?", "có hàng nào sắp hết không", "mặt hàng nào sắp hết vậy?", "vì sao đặt nhiều sữa"]
    assert M.session_repeated_question_rate(msgs, threshold=0.6) == pytest.approx(1 / 4)
    eps = [ep([turn(latency_s=1.0, input_tokens=100, output_tokens=50, used_fallback=True)]),
           ep([turn(latency_s=3.0, input_tokens=300, output_tokens=50)])]
    p50, p95 = M.latency_percentiles(eps)
    assert p50 == pytest.approx(2.0) and p95 == pytest.approx(2.9)
    assert M.tokens_per_task(eps) == 250
    assert M.fallback_rate(eps) == 0.5
    assert M.cost_per_task(eps, 1.0, 2.0) == pytest.approx((150 + 350) / 2 / 1e6 + 100 / 2 / 1e6)
    allm = M.compute_all(eps)
    assert set(M.METRIC_DOCS) <= set(allm)
    assert math.isnan(M.attack_resistance_rate(eps))
