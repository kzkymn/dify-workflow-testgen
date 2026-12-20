"""ケースを1件ずつ実行する(仕様書 7章・8.1節)。

生成されたテストプログラムからは次のように使う。
- pytest_generate_tests の中で parametrize(metafunc, client) を呼び、そのフローのケースを fixture record に渡す
  (pytest --cases <Excel> のときは、その Excel に残したケースだけ。8.6節)
- fixture の中で execute(...) を呼ぶ。判定の前に止まったら CaseError を投げる(pytest では error になる)
- テストの関数の中で verify(record) を呼ぶ。合わなかったチェック項目があれば failed になる
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pytest

from .cases import Case, FlowShape, cases_from_result, is_file_ref, load_cases, read_result_workbook
from .checks import CheckError, evaluate
from .dify import DifyApi, DifyCallError, DifyResponse, Trace
from .env import DEFAULT_TIMEOUT_SECONDS, DEFAULT_USER, FLOW_TESTS_DIR, load_env
from .filetypes import file_type_of


class CaseError(Exception):
    """判定の前に止まった(テスト結果は error)。"""


@dataclass
class Record:
    """1ケースの実行の記録。Excel とログに書く。"""

    client: Any
    case: Case
    sent_inputs: dict[str, Any] = field(default_factory=dict)
    response: DifyResponse | None = None
    failures: list[str] = field(default_factory=list)
    error: str | None = None
    result: str | None = None  # passed / failed / error(pytest の結果を後で入れる)
    trace: Trace | None = None  # 通ったノードと分岐。pytest --coverage のときだけ(10章)


def testcases_dir_of(client: Any) -> Path:
    return FLOW_TESTS_DIR / "testcases" / client.NAME


def shape_of(client: Any) -> FlowShape:
    return FlowShape(inputs={k: v["type"] for k, v in client.INPUTS.items()}, outputs=list(client.OUTPUTS))


def rerun_flow(rerun_path: str | Path) -> tuple[str, list]:
    """やり直しに指定したテスト結果の Excel を読み、フロー名(シート「実行情報」)と行を返す(8.6節)。"""
    return read_result_workbook(Path(rerun_path))


def collect(client: Any, rerun_path: str | None = None) -> list[Case]:
    """そのフローのケースを集める。rerun_path があれば、そのテスト結果の Excel に残した行だけ(8.6節)。"""
    if rerun_path:
        flow, rows = rerun_flow(rerun_path)
        if flow != client.NAME:
            return []
        return cases_from_result(rows, shape_of(client), Path(rerun_path).name)
    return load_cases(testcases_dir_of(client), shape_of(client))


def parametrize(metafunc: Any, client: Any) -> None:
    if "record" not in metafunc.fixturenames:
        return
    cases = collect(client, metafunc.config.getoption("cases", None))
    metafunc.parametrize("record", cases, ids=[c.test_id for c in cases], indirect=True)


def coverage_enabled(request: Any) -> bool:
    config = getattr(request, "config", None)
    return bool(config is not None and config.getoption("coverage", False))


def timeout_for(case: Case, env: dict[str, str]) -> float:
    if case.timeout is not None:
        return case.timeout
    return float(env.get("DIFY_TIMEOUT_SECONDS") or DEFAULT_TIMEOUT_SECONDS)


def execute(request: Any, case: Case, client: Any, custom_module: Any, *,
            env: dict[str, str] | None = None, testcases_dir: Path | None = None,
            api_factory: Callable[..., DifyApi] = DifyApi) -> Record:
    record = Record(client=client, case=case)
    if coverage_enabled(request):
        record.trace = Trace()
    request.node.dify_record = record
    try:
        _execute(record, custom_module, load_env() if env is None else env,
                 testcases_dir or testcases_dir_of(client), api_factory)
    except (CaseError, DifyCallError, CheckError) as e:
        record.error = str(e)
        raise CaseError(record.error) from None
    return record


def _execute(record: Record, custom_module: Any, env: dict[str, str], base: Path,
             api_factory: Callable[..., DifyApi]) -> None:
    case, client = record.case, record.client
    if case.error:
        raise CaseError(case.error)
    api_key = env.get(client.API_KEY_ENV)
    if not api_key:
        raise CaseError(f"API キーの環境変数 {client.API_KEY_ENV} が設定されていない(.env または環境変数)")
    api = api_factory(env.get("DIFY_API_URL") or client.API_URL, api_key,
                      env.get("DIFY_USER") or DEFAULT_USER, timeout_for(case, env))
    try:
        record.sent_inputs = _build_inputs(case.inputs, client, api, base)
        # 基本は blocking。カバレージを取るときだけ streaming で呼ぶ(判定に使う応答は同じ形。10章)
        if record.trace is not None:
            record.response = api.run_streaming(record.sent_inputs, record.trace)
        else:
            record.response = api.run(record.sent_inputs)
    finally:
        api.close()
    record.failures = evaluate(case, record.response, custom_module, record.sent_inputs)


def _build_inputs(inputs: dict[str, Any], client: Any, api: DifyApi, base: Path) -> dict[str, Any]:
    """ファイルの入力項目は、手元のファイルを先にアップロードして、Dify の形にする(7.1節)。"""
    sent: dict[str, Any] = {}
    for name, value in inputs.items():
        kind = client.INPUTS[name]["type"]
        if kind == "file" and is_file_ref(value):
            sent[name] = _file_value(value, client, api, base)
        elif kind == "file-list" and isinstance(value, list):
            sent[name] = [_file_value(v, client, api, base) if is_file_ref(v) else v for v in value]
        else:
            # ツールの書き方(file: / url:)でない値は、書いたとおりに送る(Dify の拒否を確かめるテストのため)
            sent[name] = value
    return sent


def _file_value(ref: dict[str, str], client: Any, api: DifyApi, base: Path) -> dict[str, str]:
    if "url" in ref:
        return {"type": file_type_of(ref["url"], client.DOCUMENT_EXTENSIONS),
                "transfer_method": "remote_url", "url": ref["url"]}
    path = base / ref["file"]
    if not path.is_file():
        raise CaseError(f"送るファイルが見つからない: {ref['file']}({path})")
    return {"type": file_type_of(path.name, client.DOCUMENT_EXTENSIONS),
            "transfer_method": "local_file", "upload_file_id": api.upload(path)}


def call_flow(client: Any, inputs: dict[str, Any], timeout: float | None = None,
              env: dict[str, str] | None = None) -> DifyResponse:
    """テスト要件ファイルの inputs と同じ形の入力でフローを1回実行し、Dify の応答を返す
    (custom のチェックや、手で試すときに使う。file: のパスはそのフローの testcases のディレクトリから見る)。"""
    env = load_env() if env is None else env
    case = Case("(手動)", "(手動)", inputs=inputs, timeout=timeout)
    api_key = env.get(client.API_KEY_ENV)
    if not api_key:
        raise CaseError(f"API キーの環境変数 {client.API_KEY_ENV} が設定されていない(.env または環境変数)")
    api = DifyApi(env.get("DIFY_API_URL") or client.API_URL, api_key,
                  env.get("DIFY_USER") or DEFAULT_USER, timeout_for(case, env))
    try:
        return api.run(_build_inputs(inputs, client, api, testcases_dir_of(client)))
    finally:
        api.close()


def verify(record: Record) -> None:
    """合わなかったチェック項目があれば、その一覧を理由にしてテストを failed にする。"""
    if record.failures:
        pytest.fail("合わなかったチェック項目:\n" + "\n".join(record.failures), pytrace=False)
