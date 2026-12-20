import types

import pytest

from generator.runtime.cases import Case
from generator.runtime.checks import CheckError, evaluate
from generator.runtime.dify import DifyResponse


def ok(outputs=None, status="succeeded", **data):
    return DifyResponse(200, {"data": {"status": status, "outputs": outputs or {}, "elapsed_time": 2.0,
                                       "total_tokens": 30, **data}})


REJECTED = DifyResponse(400, {"code": "invalid_param", "message": "query is required", "status": 400})


def case(*checks):
    return Case("正常系", "c1", inputs={"q": "x"}, auto_checks=list(checks))


def run(c, response, custom=None):
    return evaluate(c, response, custom or types.SimpleNamespace(), sent_inputs=c.inputs)


def test_no_checks_requires_finished_run():
    assert run(case(), ok()) == []
    assert run(case(), ok(status="partial-succeeded")) == []
    assert "Dify 実行状態: failed" in run(case(), ok(status="failed"))[0]
    assert "paused" in run(case(), ok(status="paused"))[0]
    assert "400" in run(case(), REJECTED)[0]


def test_explicit_status_check_replaces_implicit_one():
    assert run(case({"target": "http_status", "equals": 400}, {"target": "error_code", "equals": "invalid_param"}),
               REJECTED) == []
    assert run(case({"target": "run_status", "equals": "failed"}), ok(status="failed")) == []


@pytest.mark.parametrize(
    "check, outputs, passes",
    [
        ({"target": "outputs.a", "equals": "x"}, {"a": "x"}, True),
        ({"target": "outputs.a", "equals": 5}, {"a": 5.0}, True),
        ({"target": "outputs.a", "equals": 1}, {"a": True}, False),
        ({"target": "outputs.a", "not_equals": ""}, {"a": "x"}, True),
        ({"target": "outputs.a", "one_of": ["A", "B"]}, {"a": "B"}, True),
        ({"target": "outputs.a", "contains": "受付"}, {"a": "受付番号 1"}, True),
        ({"target": "outputs.a", "contains": "x"}, {"a": ["x", "y"]}, True),
        ({"target": "outputs.a", "contains": "x"}, {"a": 5}, False),
        ({"target": "outputs.a", "not_contains": "エラー"}, {"a": "ok"}, True),
        ({"target": "outputs.a", "regex": r"^\d{4}$"}, {"a": "2026"}, True),
        ({"target": "outputs.a", "not_empty": True}, {"a": ""}, False),
        ({"target": "outputs.a", "not_empty": True}, {}, False),
        ({"target": "outputs.a", "not_empty": False}, {"a": []}, True),
        ({"target": "outputs.a", "type": "number"}, {"a": 5}, True),
        ({"target": "outputs.a", "type": "number"}, {"a": True}, False),
        ({"target": "outputs.a", "type": "object"}, {"a": {"k": 1}}, True),
        ({"target": "outputs.a", "type": "array"}, {"a": []}, True),
        ({"target": "outputs.a", "type": "string"}, {"a": None}, False),
        ({"target": "outputs.a", "max_length": 3}, {"a": "abcd"}, False),
        ({"target": "outputs.a", "min_length": 2}, {"a": [1, 2]}, True),
        ({"target": "outputs.a", "min": 1}, {"a": 0.5}, False),
        ({"target": "outputs.a", "max": 30}, {"a": 30}, True),
        ({"target": "outputs.a", "is_json": True}, {"a": '{"k": 1}'}, True),
        ({"target": "outputs.a", "is_json": True}, {"a": "nope"}, False),
    ],
)
def test_conditions(check, outputs, passes):
    assert (run(case(check), ok(outputs)) == []) is passes


def test_other_targets():
    r = ok({}, status="failed", error="boom")
    assert run(case({"target": "error_message", "contains": "boom"}, {"target": "run_status", "equals": "failed"}),
               r) == []
    assert run(case({"target": "elapsed_time", "max": 1}, {"target": "run_status", "equals": "failed"}), r) != []
    assert run(case({"target": "total_tokens", "min": 1}, {"target": "run_status", "equals": "failed"}), r) == []
    assert run(case({"target": "http_status", "equals": 200}), ok()) == []
    assert run(case({"target": "error_message", "contains": "required"}, {"target": "http_status", "equals": 400}),
               REJECTED) == []


def test_failure_reason_lists_item_as_written():
    reasons = run(case({"target": "outputs.a", "contains": "受付番号"}), ok({"a": "x"}))
    assert reasons == ["target: outputs.a, contains: 受付番号"]


def test_custom_return_string_assert_and_pass():
    def f_reason(ctx):
        return "足りない"

    def f_assert(ctx):
        assert ctx.outputs["a"] == "y", "a が y ではない"

    def f_pass(ctx):
        assert ctx.case.no == "c1" and ctx.response.http_status == 200 and ctx.sent_inputs == {"q": "x"}

    mod = types.SimpleNamespace(f_reason=f_reason, f_assert=f_assert, f_pass=f_pass)
    r = ok({"a": "x"})
    assert run(case({"custom": "f_reason"}), r, mod) == ["custom: f_reason(足りない)"]
    # テストのモジュールの中では pytest が assert の詳細を書き足すので、先頭だけ確かめる
    [reason] = run(case({"custom": "f_assert"}), r, mod)
    assert reason.startswith("custom: f_assert(a が y ではない")
    assert run(case({"custom": "f_pass"}), r, mod) == []


def test_custom_crash_or_missing_is_check_error():
    def crash(ctx):
        raise KeyError("x")

    mod = types.SimpleNamespace(crash=crash)
    with pytest.raises(CheckError, match="crash"):
        run(case({"custom": "crash"}), ok(), mod)
    with pytest.raises(CheckError, match="nope"):
        run(case({"custom": "nope"}), ok(), mod)
