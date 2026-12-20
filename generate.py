"""テスト生成プログラム(仕様書 9章)。

    python generate.py              全フローのテストを生成する
    python generate.py flow1 flow2  フロー一覧の name で指定したフローだけ生成する
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

from generator.config import FlowListError, load_env, load_flows, parse_develop_url, resolve_urls, select_flows
from generator.console import ConsoleClient, ConsoleError
from generator.dsl import DslError, parse_dsl
from generator.render import install_runtime, render_flow

PROJECT_ROOT = Path(__file__).resolve().parent


class _Consoles:
    """管理画面へのログインは、管理画面の URL ごとに1回だけ行う。"""

    def __init__(self, env: dict[str, str], factory: Callable[[str], ConsoleClient]):
        self.env = env
        self.factory = factory
        self.cache: dict[str, ConsoleClient | ConsoleError] = {}

    def get(self, url: str) -> ConsoleClient:
        if url not in self.cache:
            self.cache[url] = self._login(url)
        got = self.cache[url]
        if isinstance(got, ConsoleError):
            raise got
        return got

    def _login(self, url: str) -> ConsoleClient | ConsoleError:
        email, password = self.env.get("DIFY_CONSOLE_EMAIL"), self.env.get("DIFY_CONSOLE_PASSWORD")
        if not email or not password:
            return ConsoleError("DIFY_CONSOLE_EMAIL / DIFY_CONSOLE_PASSWORD が設定されていない")
        console = self.factory(url)
        try:
            console.login(email, password)
        except ConsoleError as e:
            console.close()
            return e
        return console

    def close(self) -> None:
        for c in self.cache.values():
            if not isinstance(c, ConsoleError):
                c.close()


def main(argv: list[str], root: Path = PROJECT_ROOT,
         console_factory: Callable[[str], ConsoleClient] = ConsoleClient) -> int:
    env = load_env(root)
    try:
        flows = select_flows(load_flows(root / "input" / "flows.csv"), argv)
    except (FlowListError, OSError) as e:
        print(f"エラー: {e}")
        return 1
    out_dir = root / "flow_tests"
    install_runtime(out_dir)
    consoles = _Consoles(env, console_factory)
    failed = 0
    try:
        for flow in flows:
            if not _generate_one(flow, env, consoles, out_dir):
                failed += 1
    finally:
        consoles.close()
    print(f"生成したフロー: {len(flows) - failed} 件 / エラー: {failed} 件")
    return 1 if failed else 0


def _generate_one(flow, env, consoles: _Consoles, out_dir: Path) -> bool:
    console_url, api_url = resolve_urls(flow.develop_url, env)
    _, app_id = parse_develop_url(flow.develop_url)
    raw: bytes | None = None
    document_extensions: list[str] | None = None
    try:
        console = consoles.get(console_url)
        text = console.export_dsl(app_id)
        try:
            document_extensions = console.document_extensions()
        except ConsoleError as e:
            print(f"[{flow.name}] 文書の拡張子の一覧を管理画面から読めず、用意しておいた対応表を使う(理由: {e})")
    except ConsoleError as e:
        print(f"[{flow.name}] 管理画面から取得できず、DSL ファイルを使った(理由: {e})")
        if flow.dsl_file is None or not flow.dsl_file.is_file():
            print(f"[{flow.name}] エラー: DSL ファイルがない(dsl_file: {flow.dsl_file or '空欄'})")
            return False
        raw = flow.dsl_file.read_bytes()
        text = raw.decode("utf-8")
    try:
        app = parse_dsl(text, raw=raw)
    except DslError as e:
        print(f"[{flow.name}] エラー: {e}")
        return False
    render_flow(out_dir, flow.name, app, develop_url=flow.develop_url, api_url=api_url,
                api_key_env=flow.api_key_env, document_extensions=document_extensions)
    print(f"[{flow.name}] 生成した(Dify 上のアプリ名: {app.app_name})")
    return True


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
