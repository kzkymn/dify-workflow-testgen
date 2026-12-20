"""実行時の設定(仕様書 4章)。.env はプロジェクト直下(flow_tests の1つ上)のものを読み、環境変数を優先する。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

LIB_DIR = Path(__file__).resolve().parent
FLOW_TESTS_DIR = LIB_DIR.parent
PROJECT_ROOT = FLOW_TESTS_DIR.parent

DEFAULT_TIMEOUT_SECONDS = 300.0
DEFAULT_USER = "dify-testgen"


def load_env(project_root: Path = PROJECT_ROOT) -> dict[str, str]:
    values = {k: v for k, v in dotenv_values(Path(project_root) / ".env").items() if v is not None}
    values.update(os.environ)
    return values
