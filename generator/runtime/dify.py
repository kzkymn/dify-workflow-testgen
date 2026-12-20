"""Dify の公開 API の呼び出し(仕様書 7章)。

フローの実行は blocking が基本。カバレージを取るとき(pytest --coverage、10章)だけ streaming で呼び、
判定に使う応答は blocking と同じ形にそろえたうえで、通ったノードと分岐を Trace に記録する。
"""
from __future__ import annotations

import json
import mimetypes
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx


class DifyCallError(Exception):
    """Dify に接続できない、応答が返ってこない、ファイルを送れないなど、判定の前に止まった。"""


@dataclass
class DifyResponse:
    """Dify が返した応答。body は応答の JSON そのもの(custom のチェックで自由に使える)。"""

    http_status: int
    body: dict[str, Any] = field(default_factory=dict)

    @property
    def rejected(self) -> bool:
        """実行前に拒否された(HTTP エラー)。"""
        return self.http_status != 200

    @property
    def data(self) -> dict[str, Any]:
        d = self.body.get("data") if not self.rejected else None
        return d if isinstance(d, dict) else {}

    @property
    def run_status(self) -> str | None:
        return self.data.get("status")

    @property
    def outputs(self) -> dict[str, Any]:
        o = self.data.get("outputs")
        return o if isinstance(o, dict) else {}

    @property
    def error_message(self) -> str:
        if self.rejected:
            return str(self.body.get("message") or "")
        return str(self.data.get("error") or "")

    @property
    def error_code(self) -> str:
        return str(self.body.get("code") or "") if self.rejected else ""

    @property
    def elapsed_time(self) -> float | None:
        return self.data.get("elapsed_time")

    @property
    def total_tokens(self) -> int | None:
        return self.data.get("total_tokens")


@dataclass
class Trace:
    """streaming の通知から分かった、通ったノードと分岐(10章)。ノードごとの出力は持たない。"""

    nodes: set[str] = field(default_factory=set)
    branches: set[tuple[str, str]] = field(default_factory=set)  # (ノード ID, 分岐の ID)

    def add(self, event: dict[str, Any]) -> None:
        if event.get("event") not in ("node_finished", "iteration_completed", "loop_completed"):
            return
        d = event.get("data") or {}
        node_id = str(d.get("node_id") or "")
        if not node_id:
            return
        self.nodes.add(node_id)
        outputs = d.get("outputs") if isinstance(d.get("outputs"), dict) else {}
        if d.get("node_type") == "if-else" and outputs.get("selected_case_id"):
            self.branches.add((node_id, str(outputs["selected_case_id"])))
        if d.get("node_type") == "question-classifier" and outputs.get("class_id"):
            self.branches.add((node_id, str(outputs["class_id"])))
        # エラー時に別のパスへ進む設定のノードは、失敗すると exception になり fail-branch の線へ進む
        if d.get("status") == "exception":
            self.branches.add((node_id, "fail-branch"))
        elif d.get("status") == "succeeded":
            self.branches.add((node_id, "source"))


class DifyApi:
    def __init__(self, api_url: str, api_key: str, user: str, timeout: float,
                 transport: httpx.BaseTransport | None = None):
        self.user = user
        self.timeout = timeout
        self._http = httpx.Client(
            base_url=api_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _post(self, path: str, **kwargs) -> httpx.Response:
        try:
            return self._http.post(path, **kwargs)
        except httpx.TimeoutException as e:
            raise DifyCallError(f"Dify から応答が返ってこなかった(タイムアウト {self.timeout:g} 秒)") from e
        except httpx.HTTPError as e:
            raise DifyCallError(f"Dify に接続できなかった({type(e).__name__}: {e})") from e

    def run(self, inputs: dict[str, Any]) -> DifyResponse:
        res = self._post("workflows/run", json={"inputs": inputs, "response_mode": "blocking", "user": self.user})
        return _to_response(res)

    def run_streaming(self, inputs: dict[str, Any], trace: Trace) -> DifyResponse:
        """streaming で1回実行する(10章)。応答は blocking と同じ形にし、通ったノードと分岐を trace に入れる。
        タイムアウトは、blocking と同じく結果が出るまで全体で待つ秒数(途中の通知や ping では延びない)。
        タイムアウトで打ち切った場合も、それまでに届いた通知の分は trace に残る。"""
        box: dict[str, Any] = {}
        stopped = threading.Event()

        def work() -> None:
            try:
                with self._http.stream("POST", "workflows/run", json={
                        "inputs": inputs, "response_mode": "streaming", "user": self.user}) as res:
                    box["res"] = res
                    if res.status_code != 200:
                        res.read()
                        box["response"] = _to_response(res)
                        return
                    for line in res.iter_lines():
                        if stopped.is_set():
                            return
                        if not line.startswith("data: "):
                            continue  # ping など
                        event = json.loads(line[len("data: "):])
                        trace.add(event)
                        if event.get("event") == "workflow_finished":
                            box["response"] = DifyResponse(200, {
                                "task_id": event.get("task_id"), "workflow_run_id": event.get("workflow_run_id"),
                                "data": event.get("data") or {}})
                            return
                        if event.get("event") == "error":
                            box["response"] = DifyResponse(int(event.get("status") or 500), {
                                k: event.get(k) for k in ("code", "message", "status")})
                            return
            except Exception as e:  # 呼び出し側で DifyCallError にする
                box["exc"] = e

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            stopped.set()
            res = box.get("res")
            if res is not None:
                res.close()
            raise DifyCallError(f"Dify から応答が返ってこなかった(タイムアウト {self.timeout:g} 秒)")
        exc = box.get("exc")
        if isinstance(exc, httpx.TimeoutException):
            raise DifyCallError(f"Dify から応答が返ってこなかった(タイムアウト {self.timeout:g} 秒)") from exc
        if isinstance(exc, httpx.HTTPError):
            raise DifyCallError(f"Dify に接続できなかった({type(exc).__name__}: {exc})") from exc
        if exc is not None:
            raise DifyCallError(f"Dify の応答を読めなかった({type(exc).__name__}: {exc})") from exc
        if "response" not in box:
            raise DifyCallError("Dify の応答が途中で終わった(実行結果の通知が届かなかった)")
        return box["response"]

    def upload(self, path: Path) -> str:
        """手元のファイルを Dify にアップロードし、ファイルの ID を返す。"""
        path = Path(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as f:
            res = self._post("files/upload", data={"user": self.user}, files={"file": (path.name, f, mime)})
        if res.status_code not in (200, 201):
            raise DifyCallError(f"ファイル {path.name} をアップロードできなかった(HTTP {res.status_code}: {res.text[:200]})")
        return str(res.json()["id"])


def _to_response(res: httpx.Response) -> DifyResponse:
    try:
        body = res.json()
    except ValueError:
        body = {"message": res.text}
    if not isinstance(body, dict):
        body = {"message": str(body)}
    return DifyResponse(http_status=res.status_code, body=body)
