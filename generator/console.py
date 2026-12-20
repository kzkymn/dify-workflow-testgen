"""Dify 管理画面の内部 API の呼び出し(仕様書 5章・7.1節)。生成時だけ使う。"""
from __future__ import annotations

import httpx


class ConsoleError(Exception):
    """管理画面から取得できなかった(理由を文にして持つ)。"""


class ConsoleClient:
    def __init__(self, base_url: str, timeout: float = 30.0, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = kwargs.pop("headers", {})
        csrf = self._http.cookies.get("csrf_token")
        if csrf:
            headers["X-CSRF-Token"] = csrf
        try:
            res = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as e:
            raise ConsoleError(f"管理画面に接続できませんでした({type(e).__name__}: {e})") from e
        if res.status_code != 200:
            raise ConsoleError(f"管理画面の API がエラーを返しました(HTTP {res.status_code}: {path})")
        return res

    def _json(self, res: httpx.Response, path: str) -> dict:
        try:
            body = res.json()
        except ValueError as e:
            raise ConsoleError(f"管理画面の API の応答が JSON ではありません({path})") from e
        if not isinstance(body, dict):
            raise ConsoleError(f"管理画面の API の応答の形が想定と違います({path})")
        return body

    def login(self, email: str, password: str) -> None:
        self._request("POST", "/console/api/login", json={"email": email, "password": password})

    def export_dsl(self, app_id: str) -> str:
        path = f"/console/api/apps/{app_id}/export"
        body = self._json(self._request("GET", path, params={"include_secret": "false"}), path)
        data = body.get("data")
        if not isinstance(data, str):
            raise ConsoleError(f"管理画面の API の応答の形が想定と違います({path})")
        return data

    def document_extensions(self) -> list[str]:
        """その Dify で文書(document)として扱う拡張子(小文字、重複なし)。"""
        path = "/console/api/files/support-type"
        body = self._json(self._request("GET", path), path)
        exts = body.get("allowed_extensions")
        if not isinstance(exts, list):
            raise ConsoleError(f"管理画面の API の応答の形が想定と違います({path})")
        return sorted({str(e).lower() for e in exts})
