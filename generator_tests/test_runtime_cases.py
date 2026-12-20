import datetime

import pytest
from openpyxl import Workbook

from generator.runtime.cases import (CASE_COLUMNS, CASE_SHEET, FlowShape, RerunError, cases_from_result,
                                     load_cases, read_result_workbook)

SHAPE = FlowShape(
    inputs={"input_1": "text-input", "input_2": "file", "input_3": "file-list"},
    outputs=["output_1"],
)


def write_book(path, rows, header=CASE_COLUMNS, sheet=CASE_SHEET, extra_sheets=()):
    """rows の各行は、列名 → セルの値 の dict。"""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(list(header))
    for row in rows:
        ws.append([row.get(h) for h in header])
    for name in extra_sheets:
        wb.create_sheet(name).append(["見出し"])
    wb.save(path)


def load_one(tmp_path, **cells):
    write_book(tmp_path / "t.xlsx", [{"No.": "1", **cells}])
    cases = load_cases(tmp_path, SHAPE)
    assert len(cases) == 1
    return cases[0]


def test_loads_cases_skipping_underscore_and_lock_files_in_name_order(tmp_path):
    write_book(tmp_path / "_template.xlsx", [{"No.": "1"}])
    write_book(tmp_path / "~$正常系.xlsx", [{"No.": "9"}])
    write_book(tmp_path / "異常系.xlsx", [{"No.": "1"}])
    write_book(tmp_path / "正常系.xlsx", [{"No.": "2", "入力": "input_1: x"}, {}, {"No.": "1-2"}],
               extra_sheets=["書き方"])
    (tmp_path / "memo.txt").write_text("x", encoding="utf-8")
    cases = load_cases(tmp_path, SHAPE)
    # ファイル名の順(文字コード順)、ファイルの中は書いた順。何も書いていない行は読み飛ばす
    assert [c.test_id for c in cases] == ["正常系/2", "正常系/1-2", "異常系/1"]
    assert all(c.error is None for c in cases)


def test_full_case_fields(tmp_path):
    c = load_one(
        tmp_path,
        入力='input_1: ""',
        説明="説明",
        **{"タイムアウト(秒)": "10",
           "自動確認事項": "- target: run_status\n  equals: succeeded\n- target: outputs.output_1\n  contains: x\n"
                         "- custom: check_1",
           "手動確認事項": "見ること1\n\n見ること2\n"},
    )
    assert c.error is None
    assert (c.file, c.no, c.description, c.inputs, c.timeout) == ("t", "1", "説明", {"input_1": ""}, 10)
    assert len(c.auto_checks) == 3
    assert c.manual_checks == ["見ること1", "見ること2"]
    assert c.written["入力"] == 'input_1: ""'
    assert c.written["タイムアウト(秒)"] == "10"


def test_empty_cells_mean_no_inputs_default_timeout_and_implicit_check(tmp_path):
    c = load_one(tmp_path)
    assert (c.error, c.inputs, c.timeout, c.auto_checks, c.manual_checks) == (None, {}, None, [], [])


def test_numbers_and_dates_typed_into_cells_are_read_as_text(tmp_path):
    write_book(tmp_path / "t.xlsx", [{"No.": 3, "入力": "input_1: x", "タイムアウト(秒)": 30.0},
                                     {"No.": 4.5, "説明": datetime.datetime(2026, 12, 19)}])
    first, second = load_cases(tmp_path, SHAPE)
    assert first.no == "3" and first.timeout == 30 and first.written["タイムアウト(秒)"] == "30"
    assert second.no == "4.5" and second.description == "2026-12-19"


@pytest.mark.parametrize(
    "cells, message",
    [
        ({"No.": None, "入力": "input_1: x"}, "No."),
        ({"入力": "input_1:"}, "値を何も書いていない"),
        ({"入力": "input_1: [x"}, "入力"),
        ({"入力": "- input_1"}, "入力"),
        ({"入力": "nope: 1"}, "存在しない入力項目名: nope"),
        ({"タイムアウト(秒)": "-1"}, "タイムアウト"),
        ({"タイムアウト(秒)": "abc"}, "タイムアウト"),
        ({"自動確認事項": "- target: run_status\n  equals:"}, "値を何も書いていない"),
        ({"自動確認事項": "target: run_status"}, "自動確認事項"),
        ({"自動確認事項": "- target: nope\n  equals: 1"}, "target"),
        ({"自動確認事項": "- target: outputs.zzz\n  equals: 1"}, "zzz"),
        ({"自動確認事項": "- target: run_status\n  equals: a\n  contains: b"}, "1つ"),
        ({"自動確認事項": "- target: run_status\n  bigger: 1"}, "bigger"),
        ({"自動確認事項": "- target: elapsed_time\n  contains: a"}, "elapsed_time"),
        ({"自動確認事項": "- target: run_status\n  max: 3"}, "run_status"),
        ({"自動確認事項": "- target: run_status\n  one_of: a"}, "one_of"),
        ({"自動確認事項": "- target: run_status\n  regex: '['"}, "regex"),
        ({"自動確認事項": "- target: run_status\n  type: text"}, "type"),
        ({"自動確認事項": "- custom: f\n  target: run_status"}, "custom"),
    ],
)
def test_mistakes_become_case_errors_with_row_number(tmp_path, cells, message):
    row = {"No.": "1", **cells}
    write_book(tmp_path / "t.xlsx", [row])
    [c] = load_cases(tmp_path, SHAPE)
    assert c.error is not None
    assert message in c.error
    assert "2 行目" in c.error


def test_duplicate_no_is_error_for_later_case(tmp_path):
    write_book(tmp_path / "t.xlsx", [{"No.": "1"}, {"No.": "1"}])
    first, second = load_cases(tmp_path, SHAPE)
    assert first.error is None
    assert "重複" in second.error


def test_unknown_extra_columns_are_ignored(tmp_path):
    write_book(tmp_path / "t.xlsx", [{"No.": "1", "メモ": "x"}], header=CASE_COLUMNS + ["メモ"])
    [c] = load_cases(tmp_path, SHAPE)
    assert c.error is None


@pytest.mark.parametrize("kind", ["broken", "no_sheet", "missing_column"])
def test_broken_file_becomes_one_error_case(tmp_path, kind):
    path = tmp_path / "壊れ.xlsx"
    if kind == "broken":
        path.write_bytes(b"not an excel file")
    elif kind == "no_sheet":
        write_book(path, [{"No.": "1"}], sheet="Sheet1")
    else:
        write_book(path, [{"No.": "1"}], header=["No.", "入力"])
    cases = load_cases(tmp_path, SHAPE)
    assert len(cases) == 1
    assert cases[0].file == "壊れ"
    assert cases[0].error


def test_file_inputs_valid_forms_and_other_forms_are_sent_as_written(tmp_path):
    c = load_one(tmp_path, 入力="input_2:\n  url: https://example.com/a.png\ninput_3:\n  - file: files/a.pdf\n"
                              "  - url: https://example.com/b.pdf")
    assert c.error is None
    # 7.1節:送る前に確かめるのは、存在しない入力項目名だけ(Dify の拒否を確かめるテストのため)
    c = load_one(tmp_path, 入力="input_2: a.pdf\ninput_3:\n  - other: a.pdf")
    assert c.error is None


# ---- テスト結果の Excel を使ったやり直し(8.6節) ----

RESULT_HEADER = ["No.", "テスト要件ファイル", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項",
                 "出力", "Dify 実行状態", "エラー文", "テスト結果", "理由", "最終確認"]


def write_result(path, rows, flow="flow1"):
    write_book(path, rows, header=RESULT_HEADER)
    from openpyxl import load_workbook
    wb = load_workbook(path)
    info = wb.create_sheet("実行情報")
    for k, v in [("実行日時", "20261219-150000"), ("フロー名", flow)]:
        info.append([k, v])
    wb.save(path)


def test_rerun_reads_input_columns_and_strips_manual_numbers(tmp_path):
    path = tmp_path / "やり直し.xlsx"
    write_result(path, [
        {"No.": "3", "テスト要件ファイル": "異常系", "入力": "input_1: y", "手動確認事項": "1. 見る\n2. 2. も見る",
         "テスト結果": "failed", "出力": "output_1: z"},
        {"No.": "1", "テスト要件ファイル": "正常系", "入力": "input_1: x"},
    ])
    flow, rows = read_result_workbook(path)
    assert flow == "flow1"
    cases = cases_from_result(rows, SHAPE, path.name)
    assert [c.test_id for c in cases] == ["異常系/3", "正常系/1"]
    assert cases[0].inputs == {"input_1": "y"}
    assert cases[0].manual_checks == ["見る", "2. も見る"]


@pytest.mark.parametrize("kind", ["missing", "no_info", "no_result_sheet"])
def test_rerun_file_problems_are_reported(tmp_path, kind):
    path = tmp_path / "r.xlsx"
    if kind == "no_info":
        write_book(path, [{"No.": "1"}], header=RESULT_HEADER)
    elif kind == "no_result_sheet":
        write_book(path, [{"No.": "1"}], header=RESULT_HEADER, sheet="別のシート")
    with pytest.raises(RerunError):
        read_result_workbook(path)


def test_sheet_name_is_shared_with_result_excel():
    from generator.runtime.cases import CASE_SHEET
    assert CASE_SHEET == "テストケース"


def test_normal_file_strips_manual_numbers_and_skips_unknown_columns(tmp_path):
    d = tmp_path / "flow1"
    d.mkdir()
    write_book(d / "正常系.xlsx", [
        {"No.": "1", "入力": "input_1: x", "手動確認事項": "1. 見る\n2. 聞く", "テスト結果": "failed", "出力": "z"},
    ], header=RESULT_HEADER)
    [c] = load_cases(d, SHAPE)
    assert c.error is None and c.test_id == "正常系/1"
    assert c.manual_checks == ["見る", "聞く"]
