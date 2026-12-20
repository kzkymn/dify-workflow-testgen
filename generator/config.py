"""フロー一覧(input/flows.csv)と .env の読み込み(仕様書 3章・4章)。"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

COLUMNS = ["name", "develop_url", "api_key_env", "dsl_file"]
_DEVELOP_URL = re.compile(r"^(https?://[^/]+)/app/([^/]+)(/|$)")


class FlowListError(Exception):
    """フロー一覧の書き間違い。"""


@dataclass(frozen=True)
class Flow:
    name: str
    develop_url: str
    api_key_env: str
    dsl_file: Path | None


def validate_name(name: str) -> None:
    """name は Python の名前として使え、英字は小文字だけであること(6章)。"""
    if not name.isidentifier():
        raise FlowListError(
            f"name「{name}」は使えません。文字・数字(日本語を含む)と _ だけで、先頭は数字以外にしてください"
        )
    if re.search(r"[A-Z]", name):
        raise FlowListError(f"name「{name}」は使えません。英字は小文字だけにしてください")


def load_flows(csv_path: Path) -> list[Flow]:
    csv_path = Path(csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise FlowListError(f"{csv_path} に列がありません: {', '.join(missing)}")
        flows: list[Flow] = []
        for row in reader:
            name = (row["name"] or "").strip()
            validate_name(name)
            develop_url = (row["develop_url"] or "").strip()
            parse_develop_url(develop_url)
            dsl = (row["dsl_file"] or "").strip()
            flows.append(
                Flow(
                    name=name,
                    develop_url=develop_url,
                    api_key_env=(row["api_key_env"] or "").strip(),
                    dsl_file=(csv_path.parent / dsl) if dsl else None,
                )
            )
    seen: set[str] = set()
    for flow in flows:
        if flow.name in seen:
            raise FlowListError(f"name「{flow.name}」が重複しています")
        seen.add(flow.name)
    return flows


def parse_develop_url(url: str) -> tuple[str, str]:
    """develop_url からホスト(スキーム付き)と app-id を取り出す。"""
    m = _DEVELOP_URL.match(url)
    if not m:
        raise FlowListError(f"develop_url の形が違います: {url}(例:http://localhost/app/<app-id>/develop)")
    return m.group(1), m.group(2)


def resolve_urls(develop_url: str, env: dict[str, str]) -> tuple[str, str]:
    """管理画面の URL と公開 API の URL(5章)。.env の値があればそちらを使う。"""
    host, _ = parse_develop_url(develop_url)
    console = env.get("DIFY_CONSOLE_URL") or host
    api = env.get("DIFY_API_URL") or f"{host}/v1"
    return console.rstrip("/"), api.rstrip("/")


def load_env(project_root: Path) -> dict[str, str]:
    """.env を読み、同じ名前の環境変数があればそちらを優先する(4章)。"""
    values = {k: v for k, v in dotenv_values(Path(project_root) / ".env").items() if v is not None}
    values.update(os.environ)
    return values


def select_flows(flows: list[Flow], names: list[str]) -> list[Flow]:
    """名前の指定がなければ全フロー。フロー一覧にない名前はエラー(9章)。"""
    if not names:
        return list(flows)
    by_name = {f.name: f for f in flows}
    unknown = [n for n in names if n not in by_name]
    if unknown:
        raise FlowListError(f"フロー一覧にない name です: {', '.join(unknown)}")
    return [by_name[n] for n in names]
