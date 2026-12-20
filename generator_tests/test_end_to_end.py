"""偽の Dify サーバーを相手に、生成 → テストの実行 → Excel とログの出力 → テスト結果の Excel を使ったやり直し
までを通す(作業手順書 段階3の1、仕様書 8.6節)。"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

import generate
from fake_dify import API_KEY, APP_ID, FakeDify

ROOT = Path(__file__).resolve().parent.parent
NAME = "フロー1"
COLUMNS = ["No.", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項"]

NORMAL = [
    {"No.": "1", "入力": "q: 東京", "説明": "質問をそのまま返す", "自動確認事項": "- target: outputs.answer\n  contains: 東京"},
    {"No.": "2", "入力": "q: 文書\ndoc:\n  file: files/a.pdf",
     "自動確認事項": '- target: outputs.answer\n  contains: "doc=document:local_file:upload-1"'},
    {"No.": "3", "入力": "q: 東京", "自動確認事項": "- target: outputs.answer\n  contains: 大阪"},
    {"No.": "4", "入力": "q: 名古屋", "手動確認事項": "出力 answer を人が見る"},
    {"No.": "5", "入力": "q: 京都", "自動確認事項": "- custom: answer_has_input"},
]

ABNORMAL = [
    {"No.": "1", "入力": None,
     "自動確認事項": "- target: http_status\n  equals: 400\n- target: error_code\n  equals: invalid_param"},
    {"No.": "2", "入力": "q: slow", "タイムアウト(秒)": "1"},
    {"No.": "3", "入力": "nope: 1"},
    {"No.": "4", "入力": "q: fail",
     "自動確認事項": "- target: run_status\n  equals: failed\n- target: error_message\n  contains: broke"},
]

CUSTOM = """\
def answer_has_input(ctx):
    assert ctx.inputs["q"] in ctx.outputs["answer"], "入力が出力に含まれない"
"""


def write_cases(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "テストケース"
    ws.append(COLUMNS)
    for row in rows:
        ws.append([row.get(c) for c in COLUMNS])
    wb.save(path)


def run_pytest(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("DIFY_")}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], cwd=cwd,
                          env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    return proc.returncode, proc.stdout + proc.stderr


def result_rows(path):
    wb = load_workbook(path)
    header = [c.value for c in wb["テストケース"][1]]
    rows = [dict(zip(header, r)) for r in wb["テストケース"].iter_rows(min_row=2, values_only=True)]
    return {(r["テスト要件ファイル"], r["No."]): r for r in rows}, wb


def test_generate_run_report_and_rerun(tmp_path):
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    with FakeDify() as dify:
        (tmp_path / "input").mkdir()
        (tmp_path / "input" / "flows.csv").write_text(
            f"name,develop_url,api_key_env,dsl_file\n{NAME},{dify.url}/app/{APP_ID}/develop,FAKE_KEY,\n",
            encoding="utf-8")
        (tmp_path / ".env").write_text(
            f"DIFY_CONSOLE_EMAIL=u@example.com\nDIFY_CONSOLE_PASSWORD=pw\nFAKE_KEY={API_KEY}\n", encoding="utf-8")

        assert generate.main([], root=tmp_path) == 0

        cases_dir = tmp_path / "flow_tests" / "testcases" / NAME
        assert (cases_dir / "_template.xlsx").is_file()
        (cases_dir / "files").mkdir()
        (cases_dir / "files" / "a.pdf").write_bytes(b"%PDF-1.4")
        write_cases(cases_dir / "正常系.xlsx", NORMAL)
        write_cases(cases_dir / "異常系.xlsx", ABNORMAL)
        (tmp_path / "flow_tests" / "lib" / "clients" / NAME / "custom_checks.py").write_text(CUSTOM, encoding="utf-8")

        code, out = run_pytest(tmp_path)
        assert code == 1, out
        assert "test_flow[異常系/3]" in out, out
        assert "passed: 6件 / failed: 1件 / error: 2件" in out, out
        assert "手動確認が必要なケース: 1件(フロー1: 1件)" in out, out
        assert "タイムアウト 1 秒" in out and "存在しない入力項目名: nope" in out, out

        [run_dir] = list((tmp_path / "flow_tests" / "reports").iterdir())
        report = run_dir / f"{NAME}.xlsx"
        rows, wb = result_rows(report)
        assert len(rows) == 9
        r = rows[("正常系", "1")]
        assert (r["入力"], r["説明"], r["テスト結果"], r["理由"], r["最終確認"]) == (
            "q: 東京", "質問をそのまま返す", "passed", None, "○")
        assert rows[("正常系", "3")]["テスト結果"] == "failed" and "大阪" in rows[("正常系", "3")]["理由"]
        assert rows[("正常系", "3")]["最終確認"] == "×"
        assert rows[("正常系", "4")]["手動確認事項"] == "1. 出力 answer を人が見る"
        assert rows[("正常系", "4")]["最終確認"] is None
        r = rows[("異常系", "1")]
        assert (r["Dify 実行状態"], r["エラー文"], r["テスト結果"]) == (
            "400", "invalid_param: q is required in input form", "passed")
        assert rows[("異常系", "2")]["テスト結果"] == "error"
        assert rows[("異常系", "2")]["タイムアウト(秒)"] == "1"
        assert rows[("異常系", "4")]["テスト結果"] == "passed"
        info = {k: v for k, v in wb["実行情報"].iter_rows(values_only=True)}
        assert info["フロー名"] == NAME and info["Dify 上のアプリ名"] == "Fake Flow"
        assert len(info["DSL のハッシュ"]) == 64
        assert info["呼び出し方"] == "blocking"
        log = (run_dir / f"{NAME}.log").read_text(encoding="utf-8")
        assert "異常系/4" in log and "something broke" in log

        # やり直し(8.6節):結果の Excel を開き、異常系/2 の行だけ残して、タイムアウトを書き直し、そのまま保存する
        rerun = report
        wb = load_workbook(rerun)
        ws = wb["テストケース"]
        header = [c.value for c in ws[1]]
        for n in range(ws.max_row, 1, -1):
            if (ws.cell(n, 2).value, ws.cell(n, 1).value) != ("異常系", "2"):
                ws.delete_rows(n)
        ws.cell(2, header.index("タイムアウト(秒)") + 1).value = "10"
        wb.save(rerun)
        time.sleep(1.1)  # 実行日時(秒まで)のディレクトリが前回と別になるように

        code, out = run_pytest(tmp_path, "--cases", str(rerun))
        assert code == 0, out
        assert "passed: 1件 / failed: 0件 / error: 0件" in out and "1 passed" in out, out

    new_dir = [d for d in (tmp_path / "flow_tests" / "reports").iterdir() if d != run_dir]
    assert len(new_dir) == 1
    rows, _ = result_rows(new_dir[0] / f"{NAME}.xlsx")
    assert list(rows) == [("異常系", "2")]
    assert rows[("異常系", "2")]["テスト結果"] == "passed"
    assert rows[("異常系", "2")]["タイムアウト(秒)"] == "10"
    # 元のテスト要件ファイルは変わらない
    assert load_workbook(cases_dir / "異常系.xlsx")["テストケース"]["D3"].value == "1"


@pytest.mark.parametrize(
    "kind, message",
    [
        ("broken", "Excel として読めない"),
        # 存在しないパスでは、pytest が flow_tests/conftest.py を読む前にコマンドを解釈するので、
        # pytest のエラー「unrecognized arguments: --cases」で止まる(仕様書 8.6節)
        ("missing", "unrecognized arguments: --cases"),
    ],
)
def test_rerun_file_problems_are_usage_errors(tmp_path, kind, message):
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    from generator.render import install_runtime
    install_runtime(tmp_path / "flow_tests")
    cases_dir = tmp_path / "flow_tests" / "testcases" / NAME
    cases_dir.mkdir(parents=True)
    reports = tmp_path / "flow_tests" / "reports" / "20261220-001700"
    reports.mkdir(parents=True)
    path = reports / (f"{NAME}.xlsx" if kind == "broken" else "ない.xlsx")
    if kind == "broken":
        path.write_bytes(b"not an excel file")
    code, out = run_pytest(tmp_path, "--cases", str(path.relative_to(tmp_path)))
    assert code == 4, out
    assert message in out, out


def test_coverage_only_with_option(tmp_path):
    """--coverage のときだけ streaming で呼び、判定は同じまま、カバレージを出す(10章)。"""
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    with FakeDify() as dify:
        (tmp_path / "input").mkdir()
        (tmp_path / "input" / "flows.csv").write_text(
            f"name,develop_url,api_key_env,dsl_file\n{NAME},{dify.url}/app/{APP_ID}/develop,FAKE_KEY,\n",
            encoding="utf-8")
        (tmp_path / ".env").write_text(
            f"DIFY_CONSOLE_EMAIL=u@example.com\nDIFY_CONSOLE_PASSWORD=pw\nFAKE_KEY={API_KEY}\n", encoding="utf-8")
        assert generate.main([], root=tmp_path) == 0
        cases_dir = tmp_path / "flow_tests" / "testcases" / NAME
        write_cases(cases_dir / "正常系.xlsx", [NORMAL[0], NORMAL[3]])
        write_cases(cases_dir / "異常系.xlsx", [ABNORMAL[0], ABNORMAL[3]])

        code, out = run_pytest(tmp_path)
        assert code == 0, out
        assert "カバレージ" not in out, out
        [plain_dir] = list((tmp_path / "flow_tests" / "reports").iterdir())
        assert load_workbook(plain_dir / f"{NAME}.xlsx").sheetnames == ["テストケース", "実行情報"]
        time.sleep(1.1)

        code, out = run_pytest(tmp_path, "--coverage")
        assert code == 0, out
        # 判定は blocking のときと同じ
        assert "passed: 4件 / failed: 0件 / error: 0件" in out, out
        # 付箋のメモは分母に入らない。異常系/1 は実行前に拒否され、何も通らない
        assert f"カバレージ({NAME}): ノード 100%(3/3)、分岐 100%(2/2)" in out, out

        code, out = run_pytest(tmp_path, "--coverage", "-k", "異常系")
        assert code == 0, out
        # 異常系/4 は実行が失敗して終了ノードまで届かない。必ず100%になる数え方ではない
        assert f"カバレージ({NAME}): ノード 66%(2/3)、分岐 50%(1/2)" in out, out

    run_dirs = sorted(d for d in (tmp_path / "flow_tests" / "reports").iterdir() if d != plain_dir)
    wb = load_workbook(run_dirs[-1] / f"{NAME}.xlsx")
    info = {k: v for k, v in wb["実行情報"].iter_rows(values_only=True)}
    assert (info["呼び出し方"], info["ノードのカバレージ"], info["分岐のカバレージ"]) == (
        "streaming", "66%(2/3)", "50%(1/2)")
    rows = [[c or "" for c in r] for r in wb["カバレージ詳細"].iter_rows(min_row=2, values_only=True)]
    assert ["分岐", "東京か", "if1", "IF", "未通過"] in rows
    assert ["分岐", "東京か", "if1", "ELSE", "異常系/4"] in rows
    assert ["ノード", "終了", "e", "", "未通過"] in rows
    log = (run_dirs[-1] / f"{NAME}.log").read_text(encoding="utf-8")
    assert "node-secret-token" not in log
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            assert not any("node-secret-token" in str(v) for v in row if v)
