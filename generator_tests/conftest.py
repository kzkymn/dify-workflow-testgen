"""生成プログラム本体の単体テストの設定:プロジェクト直下を読み込めるようにする。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
