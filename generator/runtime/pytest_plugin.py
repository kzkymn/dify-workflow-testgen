"""pytest への組み込み(仕様書 8章)。flow_tests/conftest.py が読み込む。

- 各ケースの pytest の結果(passed / failed / error)を記録に入れる
- 実行の最後に、フローごとに Excel とテキストのログを書く
- コンソールに要約を表示する
- pytest --coverage のときだけ、カバレージを Excel と要約に出す(10章)
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from . import report
from .cases import RerunError
from .runner import rerun_flow
from .env import FLOW_TESTS_DIR

__all__ = ["pytest_addoption", "pytest_configure", "pytest_ignore_collect", "pytest_sessionstart", "pytest_runtest_makereport", "pytest_sessionfinish", "pytest_terminal_summary"]

_state: dict = {"run_at": None, "records": [], "excel": []}


def pytest_addoption(parser):
    parser.addoption("--cases", default=None, metavar="EXCEL",
                     help="テスト結果の Excel に残したケースだけを実行する(仕様書 8.6節)")
    parser.addoption("--coverage", action="store_true", default=False,
                     help="Dify を streaming で呼び、フローのノードと分岐のカバレージも出す(仕様書 10章)")


def pytest_configure(config):
    _state["coverage"] = bool(config.getoption("coverage", False))
    path = config.getoption("cases", None)
    _state["rerun_flow"] = None
    if path:
        try:
            _state["rerun_flow"], _ = rerun_flow(path)
        except RerunError as e:
            raise pytest.UsageError(f"--cases: {e}") from None


def pytest_ignore_collect(collection_path, config):
    # --cases のときは、指定した Excel のフロー以外のテストプログラムは読み込まない
    flow = _state.get("rerun_flow")
    name = collection_path.name
    if flow and name.startswith("test_") and name.endswith(".py") and name != f"test_{flow}.py":
        return True
    return None


def pytest_sessionstart(session):
    _state["run_at"] = datetime.now().strftime("%Y%m%d-%H%M%S")
    _state["records"] = []
    _state["excel"] = []


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    record = getattr(item, "dify_record", None)
    if record is None or record.result is not None:
        return
    if rep.when == "setup" and rep.failed:
        record.result = "error"
        if not record.error:
            record.error = _last_line(rep.longreprtext)
    elif rep.when == "call":
        record.result = "passed" if rep.passed else "failed"
        if rep.failed and not record.failures:
            record.failures = [_last_line(rep.longreprtext)]
    else:
        return
    _state["records"].append(record)


def _last_line(text: str) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def pytest_sessionfinish(session, exitstatus):
    records = _state["records"]
    if not records:
        return
    out_dir = FLOW_TESTS_DIR / "reports" / _state["run_at"]
    by_flow: dict[str, list] = {}
    for r in records:
        by_flow.setdefault(r.client.NAME, []).append(r)
    for name, recs in by_flow.items():
        xlsx = out_dir / f"{name}.xlsx"
        report.write_excel(xlsx, recs[0].client, recs, _state["run_at"], coverage=_state["coverage"])
        report.write_log(out_dir / f"{name}.log", recs[0].client, recs, _state["run_at"])
        _state["excel"].append(xlsx)


def pytest_terminal_summary(terminalreporter):
    if not _state["records"]:
        return
    terminalreporter.write_sep("=", "Dify フローのテスト結果")
    for line in report.summary_lines(_state["records"], _state["excel"], coverage=_state.get("coverage", False)):
        terminalreporter.write_line(line)
