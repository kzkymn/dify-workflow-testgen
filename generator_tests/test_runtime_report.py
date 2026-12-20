import types

from openpyxl import load_workbook

from generator.runtime import report
from generator.runtime.cases import Case
from generator.runtime.dify import DifyResponse
from generator.runtime.runner import Record

CLIENT = types.SimpleNamespace(NAME="flow1", APP_NAME="Flow One", DEVELOP_URL="http://h/app/a/develop",
                               DSL_SHA256="ab" * 32)


def rec(case, result, response=None, failures=(), error=None):
    return Record(client=CLIENT, case=case, sent_inputs=case.inputs, response=response,
                  failures=list(failures), error=error, result=result)


OK = DifyResponse(200, {"data": {"status": "succeeded", "outputs": {"answer": "1行目\n2行目", "n": 3}}})
REJ = DifyResponse(400, {"code": "invalid_param", "message": "query is required"})
RUN_ERR = DifyResponse(200, {"data": {"status": "failed", "outputs": {}, "error": "boom"}})

CHECKS = "- target: outputs.n\n  max: 1"

RECORDS = [
    rec(Case("正常系", "1", description="説明", inputs={"q": "x"}, written={"入力": "q: x"}), "passed", OK),
    rec(Case("正常系", "2", inputs={"q": "y"}, manual_checks=["見る1", "見る2"],
             written={"入力": "q: y", "タイムアウト(秒)": "30", "自動確認事項": CHECKS}),
        "failed", OK, ["target: outputs.n, max: 1"]),
    rec(Case("異常系", "1-1", inputs={}, written={"入力": ""}), "passed", REJ),
    rec(Case("異常系", "1-2", inputs={"q": "z"}, written={"入力": "q: z"}), "failed", RUN_ERR, ["最後まで実行されること"]),
    rec(Case("異常系", "3", inputs={"q": "w"}, written={"入力": "q: w"}), "error", None, error="Dify に接続できなかった"),
]


def test_columns_are_case_columns_then_result_columns():
    assert report.COLUMNS == ["No.", "テスト要件ファイル", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項",
                              "出力", "Dify 実行状態", "エラー文", "テスト結果", "理由", "最終確認"]


def test_rows_follow_spec_columns():
    rows = report.build_rows(RECORDS)
    assert [r[0] for r in rows] == ["1", "2", "1-1", "1-2", "3"]
    r1, r2, r3, r4, r5 = rows
    assert r1[1:7] == ["正常系", "q: x", "説明", "", "", ""]
    assert r1[7] == "answer: |-\n  1行目\n  2行目\nn: 3"
    assert r1[8:] == ["succeeded", "", "passed", "", "○"]
    # 入力・タイムアウト・自動確認事項は書いたとおり、手動確認事項は番号を付けて写す
    assert r2[2:7] == ["q: y", "", "30", CHECKS, "1. 見る1\n2. 見る2"]
    assert r2[11:] == ["target: outputs.n, max: 1", ""]
    assert r3[2] == "" and r3[7] == ""
    assert r3[8:10] == ["400", "invalid_param: query is required"]
    assert r4[8:10] == ["failed", "boom"] and r4[12] == "×"
    assert r5[8:12] == ["", "", "error", "Dify に接続できなかった"] and r5[12] == ""


def test_multiline_with_trailing_spaces_still_uses_block_style():
    import yaml
    value = {"a": "1行目  \n- 2行目\n"}
    text = report.to_yaml(value)
    assert text.startswith("a: |")
    assert yaml.safe_load(text) == value


def test_truncates_long_cells():
    text = "あ" * 40000
    cut = report.fit_cell(text)
    assert len(cut) <= 32767 and cut.endswith("(全文はログを参照)")
    assert report.fit_cell("短い") == "短い"


def test_write_excel_and_log(tmp_path):
    xlsx = tmp_path / "flow1.xlsx"
    report.write_excel(xlsx, CLIENT, RECORDS, "20261219-150000")
    wb = load_workbook(xlsx)
    assert wb.sheetnames == ["テストケース", "実行情報"]
    ws = wb["テストケース"]
    assert [c.value for c in ws[1]] == report.COLUMNS
    assert ws.cell(2, 2).value == "正常系"
    assert ws.cell(2, 1).number_format == "@" and ws.cell(2, 8).number_format != "@"
    assert ws.max_row == 6
    assert any("○" in (dv.formula1 or "") for dv in ws.data_validations.dataValidation)
    info = {r[0].value: r[1].value for r in wb["実行情報"].iter_rows()}
    assert info["実行日時"] == "20261219-150000"
    assert info["フロー名"] == "flow1"
    assert info["Dify 上のアプリ名"] == "Flow One"
    assert info["Dify の URL"] == "http://h/app/a/develop"
    assert info["DSL のハッシュ"] == "ab" * 32
    assert info["呼び出し方"] == "blocking"
    assert "ノードのカバレージ" not in info

    log = tmp_path / "flow1.log"
    report.write_log(log, CLIENT, RECORDS, "20261219-150000")
    text = log.read_text(encoding="utf-8")
    assert "正常系/1" in text and "異常系/3" in text and "No.: 1-2" in text
    assert "1行目" in text and "query is required" in text and "Dify に接続できなかった" in text


def test_summary_lines(tmp_path):
    other = types.SimpleNamespace(NAME="flow2")
    records = RECORDS + [Record(client=other, case=Case("a", "x", manual_checks=["m"]), result="passed")]
    lines = report.summary_lines(records, [tmp_path / "flow1.xlsx", tmp_path / "flow2.xlsx"])
    text = "\n".join(lines)
    assert "passed: 3件" in text and "failed: 2件" in text and "error: 1件" in text
    assert "flow1 異常系/3: Dify に接続できなかった" in text
    assert "手動確認が必要なケース: 2件(flow1: 1件、flow2: 1件)" in text
    assert "flow1.xlsx ほか" in text


# ---- カバレージ(10章) ----

COV_CLIENT = types.SimpleNamespace(
    NAME="flow1", APP_NAME="Flow One", DEVELOP_URL="http://h/app/a/develop", DSL_SHA256="ab" * 32,
    COVERAGE_NODES=[{"id": "s", "title": "開始", "type": "start"}, {"id": "if1", "title": "分岐", "type": "if-else"},
                    {"id": "a", "title": "パスA", "type": "code"}, {"id": "b", "title": "パスB", "type": "code"}],
    COVERAGE_BRANCHES=[{"node_id": "if1", "node_title": "分岐", "branch_id": "c1", "label": "IF"},
                       {"node_id": "if1", "node_title": "分岐", "branch_id": "false", "label": "ELSE"}],
)


def cov_rec(no, nodes, branches):
    from generator.runtime.dify import Trace
    r = Record(client=COV_CLIENT, case=Case("正常系", no, written={"入力": ""}), response=OK, result="passed")
    r.trace = Trace(set(nodes), set(branches))
    return r


COV_RECORDS = [
    cov_rec("1", {"s", "if1", "a"}, {("if1", "c1"), ("a", "source")}),
    cov_rec("2", {"s", "if1", "a"}, {("if1", "c1")}),
]


def test_coverage_rows_list_tests_and_mark_never_passed():
    rows = report.coverage_rows(COV_CLIENT, COV_RECORDS)
    assert rows == [
        ["ノード", "開始", "s", "", "正常系/1\n正常系/2"],
        ["ノード", "分岐", "if1", "", "正常系/1\n正常系/2"],
        ["ノード", "パスA", "a", "", "正常系/1\n正常系/2"],
        ["ノード", "パスB", "b", "", "未通過"],
        ["分岐", "分岐", "if1", "IF", "正常系/1\n正常系/2"],
        ["分岐", "分岐", "if1", "ELSE", "未通過"],
    ]


def test_coverage_is_not_always_full():
    assert report.coverage_counts(COV_CLIENT, COV_RECORDS[:1]) == (3, 4, 1, 2)
    no_trace = Record(client=COV_CLIENT, case=Case("異常系", "1"), result="error")
    assert report.coverage_counts(COV_CLIENT, [no_trace]) == (0, 4, 0, 2)


def test_coverage_sheet_and_summary_only_with_coverage(tmp_path):
    plain, cov = tmp_path / "plain.xlsx", tmp_path / "cov.xlsx"
    report.write_excel(plain, COV_CLIENT, COV_RECORDS, "20261220-120000")
    report.write_excel(cov, COV_CLIENT, COV_RECORDS, "20261220-120000", coverage=True)
    assert load_workbook(plain).sheetnames == ["テストケース", "実行情報"]
    wb = load_workbook(cov)
    assert wb.sheetnames == ["テストケース", "実行情報", "カバレージ詳細"]
    info = {r[0].value: r[1].value for r in wb["実行情報"].iter_rows()}
    assert info["呼び出し方"] == "streaming"
    assert info["ノードのカバレージ"] == "75%(3/4)"
    assert info["分岐のカバレージ"] == "50%(1/2)"
    ws = wb["カバレージ詳細"]
    assert [c.value for c in ws[1]] == ["種類", "ノード名", "ノード ID", "分岐", "通ったテスト"]
    assert ws.max_row == 7
    assert not any("カバレージ" in line for line in report.summary_lines(COV_RECORDS, [cov]))
    assert "カバレージ(flow1): ノード 75%(3/4)、分岐 50%(1/2)" in report.summary_lines(COV_RECORDS, [cov], coverage=True)


def test_coverage_ratio_is_floored_and_no_branch_is_written():
    assert report.coverage_ratio(2, 3) == "66%(2/3)"
    assert report.coverage_ratio(99, 100) == "99%(99/100)"
    assert report.coverage_ratio(5, 5) == "100%(5/5)"
    assert report.coverage_ratio(0, 0, none="分岐なし") == "分岐なし"


def test_summary_line_for_flow_without_branches():
    client = types.SimpleNamespace(NAME="flow1", COVERAGE_NODES=[{"id": "s", "title": "開始", "type": "start"}],
                                   COVERAGE_BRANCHES=[])
    r = Record(client=client, case=Case("正常系", "1"), result="passed")
    from generator.runtime.dify import Trace
    r.trace = Trace({"s"}, set())
    assert "カバレージ(flow1): ノード 100%(1/1)、分岐なし" in report.summary_lines([r], [], coverage=True)
