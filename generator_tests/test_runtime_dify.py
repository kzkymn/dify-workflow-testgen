import json
import time

import httpx
import pytest

from generator.runtime.dify import DifyApi, DifyCallError, Trace
from generator.runtime.filetypes import file_type_of


def test_file_type_of_uses_table_and_document_override():
    assert file_type_of("a.PNG") == "image"
    assert file_type_of("a.mp3") == "audio"
    assert file_type_of("a.pdf") == "document"
    assert file_type_of("a.zip") == "custom"
    assert file_type_of("a.pdf", document_extensions=["txt"]) == "custom"
    assert file_type_of("https://x/y/b.webm?q=1") == "video"


def api(handler, **kw):
    return DifyApi("http://h/v1", "app-key", "tester", timeout=5, transport=httpx.MockTransport(handler), **kw)


def test_run_success_response():
    def handler(request):
        assert request.url.path == "/v1/workflows/run"
        assert request.headers["Authorization"] == "Bearer app-key"
        body = json.loads(request.content)
        assert body == {"inputs": {"q": "x"}, "response_mode": "blocking", "user": "tester"}
        return httpx.Response(
            200,
            json={
                "task_id": "t",
                "workflow_run_id": "r",
                "data": {"status": "succeeded", "outputs": {"answer": "A"}, "error": None,
                         "elapsed_time": 1.5, "total_tokens": 10},
            },
        )

    r = api(handler).run({"q": "x"})
    assert r.http_status == 200
    assert r.run_status == "succeeded"
    assert r.outputs == {"answer": "A"}
    assert r.error_message == ""
    assert r.error_code == ""
    assert r.elapsed_time == 1.5
    assert r.total_tokens == 10


def test_run_failed_run_has_error_message():
    def handler(request):
        return httpx.Response(200, json={"data": {"status": "failed", "outputs": {}, "error": "boom"}})

    r = api(handler).run({})
    assert (r.run_status, r.error_message) == ("failed", "boom")


def test_run_rejected_before_execution():
    def handler(request):
        return httpx.Response(400, json={"code": "invalid_param", "message": "query is required", "status": 400})

    r = api(handler).run({})
    assert r.http_status == 400
    assert r.run_status is None
    assert r.error_code == "invalid_param"
    assert r.error_message == "query is required"
    assert r.outputs == {}


def test_run_timeout_raises_call_error():
    def handler(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(DifyCallError, match="タイムアウト 5 秒"):
        api(handler).run({})


def test_run_connection_error_raises_call_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(DifyCallError, match="接続"):
        api(handler).run({})


def test_upload_file_sends_file_and_user(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF")

    def handler(request):
        assert request.url.path == "/v1/files/upload"
        body = request.content
        assert b'name="user"' in body and b"tester" in body
        assert b'filename="a.pdf"' in body
        return httpx.Response(201, json={"id": "up-1", "name": "a.pdf"})

    assert api(handler).upload(f) == "up-1"


def test_upload_rejected_raises_call_error_with_status(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"x")
    with pytest.raises(DifyCallError, match="415"):
        api(lambda r: httpx.Response(415, json={"message": "Unsupported"})).upload(f)


# ---- streaming(カバレージを取るときだけ使う。10章) ----

def sse(*events):
    """Dify の streaming の応答の形(data: で始まる行と ping の行)にする。"""
    out = ["event: ping\n\n"]
    for e in events:
        out.append("data: " + json.dumps(e, ensure_ascii=False) + "\n\n")
    return "".join(out).encode("utf-8")


FINISHED = {"event": "workflow_finished", "task_id": "t", "workflow_run_id": "r",
            "data": {"status": "succeeded", "outputs": {"answer": "A"}, "error": None,
                     "elapsed_time": 1.5, "total_tokens": 10}}


def node(node_id, node_type, status="succeeded", outputs=None, event="node_finished"):
    return {"event": event, "data": {"node_id": node_id, "node_type": node_type, "status": status,
                                     "outputs": outputs or {"secret": "token-123"}}}


def test_streaming_gives_same_response_as_blocking_and_records_passed_nodes_and_branches():
    def handler(request):
        assert json.loads(request.content)["response_mode"] == "streaming"
        return httpx.Response(200, content=sse(
            {"event": "workflow_started", "data": {}},
            node("s", "start"),
            node("if1", "if-else", outputs={"result": True, "selected_case_id": "c2"}),
            node("qc", "question-classifier", outputs={"class_name": "果物", "class_id": "k1"}),
            node("code1", "code", status="exception"),
            node("code2", "code"),
            node("it_body", "template-transform"),
            node("it", "iteration", event="iteration_completed"),
            node("lp", "loop", event="loop_completed"),
            {"event": "node_started", "data": {"node_id": "never_finished", "node_type": "code"}},
            {"event": "text_chunk", "data": {"text": "A"}},
            FINISHED,
        ), headers={"Content-Type": "text/event-stream"})

    trace = Trace()
    r = api(handler).run_streaming({"q": "x"}, trace)
    assert (r.http_status, r.run_status, r.outputs, r.elapsed_time, r.total_tokens) == (200, "succeeded", {"answer": "A"}, 1.5, 10)
    assert trace.nodes == {"s", "if1", "qc", "code1", "code2", "it_body", "it", "lp"}
    assert {("if1", "c2"), ("qc", "k1"), ("code1", "fail-branch"), ("code2", "source")} <= trace.branches
    # ノードごとの出力は持たない
    assert "token-123" not in repr(trace) and "token-123" not in json.dumps(r.body, ensure_ascii=False)


def test_streaming_rejected_before_execution_is_same_as_blocking():
    def handler(request):
        return httpx.Response(400, json={"code": "invalid_param", "message": "q is required", "status": 400})

    trace = Trace()
    r = api(handler).run_streaming({}, trace)
    assert (r.http_status, r.error_code, r.error_message) == (400, "invalid_param", "q is required")
    assert trace.nodes == set()


def test_streaming_error_event_becomes_error_response():
    def handler(request):
        return httpx.Response(200, content=sse(
            node("s", "start"),
            {"event": "error", "task_id": "t", "status": 500, "code": "internal_server_error", "message": "boom"},
        ))

    trace = Trace()
    r = api(handler).run_streaming({}, trace)
    assert (r.http_status, r.error_code, r.error_message) == (500, "internal_server_error", "boom")
    assert trace.nodes == {"s"}


def test_streaming_without_finish_is_a_call_error():
    def handler(request):
        return httpx.Response(200, content=sse(node("s", "start")))

    with pytest.raises(DifyCallError, match="途中で終わった"):
        api(handler).run_streaming({}, Trace())


def test_streaming_timeout_is_total_wait_and_keeps_nodes_reached():
    def slow_stream():
        yield sse(node("s", "start"))
        for _ in range(30):  # 届き続ける ping があっても、全体の待ち時間で打ち切る
            time.sleep(0.1)
            yield b"event: ping\n\n"
        yield sse(FINISHED)

    def handler(request):
        return httpx.Response(200, content=slow_stream())

    trace = Trace()
    started = time.monotonic()
    with pytest.raises(DifyCallError, match="タイムアウト 0.5 秒"):
        DifyApi("http://h/v1", "k", "u", timeout=0.5, transport=httpx.MockTransport(handler)).run_streaming({}, trace)
    assert time.monotonic() - started < 2
    assert trace.nodes == {"s"}
