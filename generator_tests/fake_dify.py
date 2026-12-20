"""通しの確認に使う、偽の Dify サーバー(管理画面の API と公開 API の一部だけをまねる)。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_ID = "app-1"
API_KEY = "app-secret"

DSL = """\
app:
  mode: workflow
  name: Fake Flow
workflow:
  graph:
    nodes:
    - id: s
      data:
        type: start
        title: 開始
        variables:
        - {variable: q, label: q, type: text-input, required: true, max_length: 10, options: []}
        - {variable: doc, label: doc, type: file, required: false, allowed_file_types: [document]}
    - id: if1
      data:
        type: if-else
        title: 東京か
        cases:
        - case_id: c1
          logical_operator: and
          conditions: [{variable_selector: [s, q], comparison_operator: contains, value: 東京}]
    - id: note1
      type: custom-note
      data: {type: ''}
    - id: e
      data:
        type: end
        title: 終了
        outputs:
        - {variable: answer, value_selector: [x, a], value_type: string}
"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, headers=()):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        if self.path.startswith(f"/console/api/apps/{APP_ID}/export"):
            return self._send(200, {"data": DSL})
        if self.path == "/console/api/files/support-type":
            return self._send(200, {"allowed_extensions": ["pdf", "txt"]})
        self._send(404, {"message": "not found"})

    def do_POST(self):
        body = self._body()
        if self.path == "/console/api/login":
            return self._send(200, {"result": "success"},
                              [("Set-Cookie", "access_token=a; Path=/"), ("Set-Cookie", "csrf_token=c; Path=/")])
        if self.headers.get("Authorization") != f"Bearer {API_KEY}":
            return self._send(401, {"code": "unauthorized", "message": "Invalid token", "status": 401})
        if self.path == "/v1/files/upload":
            return self._send(201, {"id": "upload-1", "name": "a.pdf"})
        if self.path == "/v1/workflows/run":
            return self._run(json.loads(body))
        self._send(404, {"message": "not found"})

    def _run(self, req):
        inputs = req["inputs"]
        if "q" not in inputs:
            return self._send(400, {"code": "invalid_param", "message": "q is required in input form", "status": 400})
        q = inputs["q"]
        if q == "slow":
            time.sleep(3)
        if q == "fail":
            data = {"status": "failed", "outputs": {}, "error": "something broke"}
        else:
            answer = f"echo: {q}"
            if "doc" in inputs:
                d = inputs["doc"]
                answer += f" / doc={d['type']}:{d['transfer_method']}:{d.get('upload_file_id')}"
            data = {"status": "succeeded", "outputs": {"answer": answer}, "error": None}
        data.update({"elapsed_time": 0.1, "total_tokens": 7})
        if req.get("response_mode") == "streaming":
            return self._stream(q, data)
        self._send(200, {"task_id": "t", "workflow_run_id": "r", "data": data})

    def _stream(self, q, data):
        """streaming の応答。ノードの通知には、Excel やログに書いてはいけない出力(トークン)も入れておく。"""
        def node(node_id, node_type, outputs, status="succeeded"):
            return {"event": "node_finished", "task_id": "t", "workflow_run_id": "r",
                    "data": {"node_id": node_id, "node_type": node_type, "status": status, "outputs": outputs}}
        events = [{"event": "workflow_started", "task_id": "t", "workflow_run_id": "r", "data": {}},
                  node("s", "start", {"q": q, "token": "node-secret-token"}),
                  node("if1", "if-else", {"result": "東京" in q, "selected_case_id": "c1" if "東京" in q else "false"})]
        if data["status"] == "succeeded":
            events.append(node("e", "end", {"answer": data["outputs"]["answer"]}))
        events.append({"event": "workflow_finished", "task_id": "t", "workflow_run_id": "r", "data": data})
        raw = "event: ping\n\n" + "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)
        raw = raw.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class FakeDify:
    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
