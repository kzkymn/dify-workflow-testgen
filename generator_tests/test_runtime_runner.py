import json
import time
import types

import httpx
import pytest

from generator.runtime import runner
from generator.runtime.cases import Case
from generator.runtime.dify import DifyApi


def make_client(tmp_path, **over):
    values = dict(
        NAME="flow1", APP_NAME="Flow One", DEVELOP_URL="http://h/app/a/develop", API_URL="http://h/v1",
        API_KEY_ENV="KEY1", DSL_SHA256="0" * 64,
        INPUTS={"q": {"type": "text-input"}, "doc": {"type": "file"}, "docs": {"type": "file-list"}},
        OUTPUTS={"answer": "string"}, DOCUMENT_EXTENSIONS=None,
    )
    values.update(over)
    return types.SimpleNamespace(**values)


class FakeNode:
    pass


class FakeRequest:
    def __init__(self):
        self.node = FakeNode()


def fake_api_factory(handler):
    def factory(api_url, api_key, user, timeout):
        assert (api_url, api_key, user) == ("http://h/v1", "secret", "tester")
        return DifyApi(api_url, api_key, user, timeout, transport=httpx.MockTransport(handler))
    return factory


ENV = {"KEY1": "secret", "DIFY_USER": "tester"}


def test_execute_uploads_files_and_records_result(tmp_path):
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "a.pdf").write_bytes(b"%PDF")
    seen = {}

    def handler(request):
        if request.url.path.endswith("/files/upload"):
            return httpx.Response(201, json={"id": "up-1"})
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": {"status": "succeeded", "outputs": {"answer": "A"}}})

    case = Case("正常系", "c1", inputs={"q": "x", "doc": {"file": "files/a.pdf"},
                                     "docs": [{"url": "https://e.com/b.png"}]},
                auto_checks=[{"target": "outputs.answer", "equals": "A"}])
    req = FakeRequest()
    rec = runner.execute(req, case, make_client(tmp_path), types.SimpleNamespace(),
                         env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    assert req.node.dify_record is rec
    assert rec.failures == [] and rec.error is None
    assert seen["body"]["inputs"] == {
        "q": "x",
        "doc": {"type": "document", "transfer_method": "local_file", "upload_file_id": "up-1"},
        "docs": [{"type": "image", "transfer_method": "remote_url", "url": "https://e.com/b.png"}],
    }
    assert seen["body"]["user"] == "tester"
    runner.verify(rec)


def test_verify_fails_with_reasons(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"data": {"status": "succeeded", "outputs": {"answer": "B"}}})

    case = Case("正常系", "c1", auto_checks=[{"target": "outputs.answer", "equals": "A"}])
    rec = runner.execute(FakeRequest(), case, make_client(tmp_path), types.SimpleNamespace(),
                         env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    with pytest.raises(pytest.fail.Exception, match="outputs.answer"):
        runner.verify(rec)


@pytest.mark.parametrize(
    "case, env, message",
    [
        (Case("t", "c1", error="書き間違い: x"), ENV, "書き間違い"),
        (Case("t", "c1"), {"DIFY_USER": "tester"}, "KEY1"),
        (Case("t", "c1", inputs={"doc": {"file": "files/none.pdf"}}), ENV, "none.pdf"),
    ],
)
def test_execute_errors_are_recorded_and_raised(tmp_path, case, env, message):
    req = FakeRequest()
    with pytest.raises(runner.CaseError, match=message):
        runner.execute(req, case, make_client(tmp_path), types.SimpleNamespace(), env=env,
                       testcases_dir=tmp_path, api_factory=fake_api_factory(lambda r: httpx.Response(500)))
    assert message in req.node.dify_record.error


def test_settings_timeout_order(tmp_path):
    assert runner.timeout_for(Case("t", "c", timeout=5), {"DIFY_TIMEOUT_SECONDS": "60"}) == 5
    assert runner.timeout_for(Case("t", "c"), {"DIFY_TIMEOUT_SECONDS": "60"}) == 60
    assert runner.timeout_for(Case("t", "c"), {}) == 300


def test_file_inputs_not_in_tool_form_are_sent_as_written(tmp_path):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(400, json={"code": "invalid_param", "message": "bad"})

    raw = {"type": "document", "transfer_method": "remote_url", "url": "https://e.com/a.pdf"}
    case = Case("異常系", "c1", inputs={"doc": "a.pdf", "docs": [raw, {"url": "https://e.com/b.png"}]})
    runner.execute(FakeRequest(), case, make_client(tmp_path), types.SimpleNamespace(),
                   env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    assert seen["body"]["inputs"] == {
        "doc": "a.pdf",
        "docs": [raw, {"type": "image", "transfer_method": "remote_url", "url": "https://e.com/b.png"}],
    }


# ---- カバレージ(10章) ----

class FakeConfig:
    def __init__(self, coverage):
        self.coverage = coverage

    def getoption(self, name, default=None):
        return self.coverage if name == "coverage" else default


def test_execute_uses_blocking_and_no_trace_without_coverage(tmp_path):
    modes = []

    def handler(request):
        modes.append(json.loads(request.content)["response_mode"])
        return httpx.Response(200, json={"data": {"status": "succeeded", "outputs": {"answer": "A"}}})

    req = FakeRequest()
    req.config = FakeConfig(False)
    rec = runner.execute(req, Case("正常系", "1", inputs={"q": "x"}), make_client(tmp_path), types.SimpleNamespace(),
                         env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    assert modes == ["blocking"] and rec.trace is None


def test_execute_uses_streaming_and_records_trace_with_coverage(tmp_path):
    def handler(request):
        assert json.loads(request.content)["response_mode"] == "streaming"
        events = [{"event": "node_finished", "data": {"node_id": "s", "node_type": "start", "status": "succeeded"}},
                  {"event": "workflow_finished", "data": {"status": "succeeded", "outputs": {"answer": "A"}}}]
        return httpx.Response(200, content="".join(f"data: {json.dumps(e)}\n\n" for e in events).encode())

    req = FakeRequest()
    req.config = FakeConfig(True)
    case = Case("正常系", "1", inputs={"q": "x"}, auto_checks=[{"target": "outputs.answer", "equals": "A"}])
    rec = runner.execute(req, case, make_client(tmp_path), types.SimpleNamespace(),
                         env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    assert rec.failures == [] and rec.trace.nodes == {"s"}


def test_execute_keeps_trace_when_streaming_times_out(tmp_path):
    def handler(request):
        def body():
            yield b'data: {"event": "node_finished", "data": {"node_id": "s", "node_type": "start", "status": "succeeded"}}\n\n'
            time.sleep(3)
        return httpx.Response(200, content=body())

    req = FakeRequest()
    req.config = FakeConfig(True)
    case = Case("正常系", "1", inputs={"q": "x"}, timeout=0.3)
    with pytest.raises(runner.CaseError, match="タイムアウト"):
        runner.execute(req, case, make_client(tmp_path), types.SimpleNamespace(),
                       env=ENV, testcases_dir=tmp_path, api_factory=fake_api_factory(handler))
    assert req.node.dify_record.trace.nodes == {"s"}
