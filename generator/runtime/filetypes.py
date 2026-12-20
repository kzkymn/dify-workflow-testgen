"""拡張子からファイルの種類を決める(仕様書 7.1節)。対応表は filetypes.json。"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

_TABLE_PATH = Path(__file__).with_name("filetypes.json")
_KINDS = ("image", "video", "audio", "document")


def _table() -> dict[str, set[str]]:
    raw = json.loads(_TABLE_PATH.read_text(encoding="utf-8"))
    return {k: {e.lower() for e in raw.get(k, [])} for k in _KINDS}


def extension_of(path_or_url: str) -> str:
    if "://" in path_or_url:
        path_or_url = urlparse(path_or_url).path
    return PurePosixPath(path_or_url.replace("\\", "/")).suffix.lstrip(".").lower()


def file_type_of(path_or_url: str, document_extensions: list[str] | None = None) -> str:
    """image / video / audio / document / custom のどれか。
    document_extensions があれば、文書の拡張子はそちらを使う(生成時に管理画面から読んだ一覧)。"""
    table = _table()
    if document_extensions is not None:
        table["document"] = {e.lower() for e in document_extensions}
    ext = extension_of(path_or_url)
    for kind in _KINDS:
        if ext in table[kind]:
            return kind
    return "custom"
