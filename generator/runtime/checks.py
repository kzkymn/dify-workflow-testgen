"""auto_checks の判定と custom の呼び出し(仕様書 7.2節・8.1節)。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .cases import Case
from .dify import DifyResponse

FINISHED = ("succeeded", "partial-succeeded")
_MISSING = object()


class CheckError(Exception):
    """custom の関数が見つからない、または関数自体がエラーで止まった(テスト結果は error)。"""


@dataclass
class CheckContext:
    """custom の関数が受け取るもの。ケース、実際に送った入力、Dify の応答のすべて。"""

    case: Case
    sent_inputs: dict[str, Any]
    response: DifyResponse

    @property
    def inputs(self) -> dict[str, Any]:
        """テスト要件ファイルに書いた入力。"""
        return self.case.inputs

    @property
    def outputs(self) -> dict[str, Any]:
        return self.response.outputs


def evaluate(case: Case, response: DifyResponse, custom_module: Any, sent_inputs: dict[str, Any]) -> list[str]:
    """合わなかったチェック項目を、テスト要件ファイルに書いたとおりの文で返す(空なら passed)。"""
    failures: list[str] = []
    targets = {item.get("target") for item in case.auto_checks}
    if not targets & {"run_status", "http_status"}:
        if response.rejected or response.run_status not in FINISHED:
            state = f"HTTP {response.http_status}" if response.rejected else response.run_status
            failures.append(f"最後まで実行されること(暗黙のチェック。Dify 実行状態: {state})")
    ctx = CheckContext(case, sent_inputs, response)
    for item in case.auto_checks:
        if "custom" in item:
            reason = _run_custom(item["custom"], custom_module, ctx)
            if reason is not None:
                failures.append(f"custom: {item['custom']}({reason})")
            continue
        cond = next(k for k in item if k != "target")
        if not _holds(cond, _value_of(item["target"], response), item[cond]):
            failures.append(f"target: {item['target']}, {cond}: {_show(item[cond])}")
    return failures


def _run_custom(name: str, module: Any, ctx: CheckContext) -> str | None:
    func = getattr(module, name, None)
    if not callable(func):
        raise CheckError(f"custom_checks.py に関数 {name} がない")
    try:
        result = func(ctx)
    except AssertionError as e:
        return str(e) or "assert が成り立たなかった"
    except Exception as e:
        raise CheckError(f"custom_checks.py の関数 {name} がエラーで止まった({type(e).__name__}: {e})") from e
    if result is None or result is True:
        return None
    if result is False:
        return "False を返した"
    return str(result)


def _value_of(target: str, response: DifyResponse) -> Any:
    if target.startswith("outputs."):
        return response.outputs.get(target[len("outputs."):], _MISSING)
    value = {
        "run_status": response.run_status,
        "error_message": response.error_message,
        "error_code": response.error_code,
        "http_status": response.http_status,
        "elapsed_time": response.elapsed_time,
        "total_tokens": response.total_tokens,
    }[target]
    return _MISSING if value is None else value


def _json_type(value: Any) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return None


def _same(a: Any, b: Any) -> bool:
    ta, tb = _json_type(a), _json_type(b)
    return ta == tb and a == b


def _is_empty(value: Any) -> bool:
    return value is _MISSING or value is None or value in ("", [], {})


def _holds(cond: str, value: Any, expected: Any) -> bool:
    if cond == "not_empty":
        return (not _is_empty(value)) is expected
    if value is _MISSING:
        return False
    t = _json_type(value)
    if cond == "equals":
        return _same(value, expected)
    if cond == "not_equals":
        return not _same(value, expected)
    if cond == "one_of":
        return any(_same(value, e) for e in expected)
    if cond in ("contains", "not_contains"):
        if t not in ("string", "array"):
            return False
        found = expected in value
        return found if cond == "contains" else not found
    if cond == "regex":
        return t == "string" and re.search(expected, value) is not None
    if cond == "type":
        return t == expected
    if cond in ("min_length", "max_length"):
        if t not in ("string", "array"):
            return False
        return len(value) >= expected if cond == "min_length" else len(value) <= expected
    if cond in ("min", "max"):
        if t != "number":
            return False
        return value >= expected if cond == "min" else value <= expected
    if cond == "is_json":
        return (t == "string" and _parses(value)) is expected
    raise ValueError(cond)


def _parses(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _show(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
