"""テスト要件ファイル(Excel)の読み込みと、書き間違いのチェック(仕様書 6.1節・7章・8.6節)。

書き間違いのあるケースは、error(理由の文)を持ったケースとして返す。テストの実行時に error になる。
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook

CASE_SHEET = "テストケース"  # テスト要件ファイルとテスト結果の Excel で同じシート名(6.1節・8.4節)
INFO_SHEET = "実行情報"
FILE_COLUMN = "テスト要件ファイル"
# テスト要件ファイルの列(7.1節)。この順に並べる
CASE_COLUMNS = ["No.", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項"]
# テスト結果の Excel に、書いたとおりに写す列(8.4節)
WRITTEN_COLUMNS = ["入力", "タイムアウト(秒)", "自動確認事項"]

STRING_TARGETS = {"run_status", "error_message", "error_code"}
NUMBER_TARGETS = {"http_status", "elapsed_time", "total_tokens"}
CONDITIONS = {
    "equals", "not_equals", "one_of", "contains", "not_contains", "regex", "not_empty",
    "type", "min_length", "max_length", "min", "max", "is_json",
}
STRING_CONDITIONS = CONDITIONS - {"min", "max"}
NUMBER_CONDITIONS = {"equals", "not_equals", "one_of", "type", "min", "max"}
TYPES = {"string", "number", "boolean", "object", "array"}
_MANUAL_NUMBER = re.compile(r"^\d+\.\s")


@dataclass(frozen=True)
class FlowShape:
    """書き間違いのチェックに使う、フローの入力項目(名前 → 型)と出力項目名。"""

    inputs: dict[str, str]
    outputs: list[str]


@dataclass
class Case:
    file: str
    no: str
    description: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    timeout: float | None = None
    auto_checks: list[dict[str, Any]] = field(default_factory=list)
    manual_checks: list[str] = field(default_factory=list)
    error: str | None = None
    # セルに書いたとおりの文字(テスト結果の Excel にそのまま写す。8.4節)
    written: dict[str, str] = field(default_factory=dict)

    @property
    def test_id(self) -> str:
        return f"{self.file}/{self.no}"


class RerunError(Exception):
    """やり直しに指定した Excel が読めない(8.6節)。"""


class _Mistake(Exception):
    pass


# ---- 読み込み ----

def load_cases(directory: Path, shape: FlowShape) -> list[Case]:
    """directory の、_ と ~$ で始まらない .xlsx をファイル名の順に読む。"""
    cases: list[Case] = []
    for path in sorted(Path(directory).glob("*.xlsx")):
        if path.name.startswith(("_", "~$")):
            continue
        cases.extend(_load_file(path, shape))
    return cases


def _load_file(path: Path, shape: FlowShape) -> list[Case]:
    stem = path.stem
    try:
        rows = _read_sheet(path, CASE_SHEET, CASE_COLUMNS)
    except _Mistake as e:
        return [Case(stem, "(読み込みエラー)", error=f"{path.name}: {e}")]
    return _to_cases(rows, shape, path.name, file_of=lambda cells: stem)


def read_result_workbook(path: Path) -> tuple[str, list[tuple[int, dict[str, str]]]]:
    """やり直しに使うテスト結果の Excel から、フロー名と行を読む(8.6節)。"""
    path = Path(path)
    if not path.is_file():
        raise RerunError(f"ファイルが見つからない: {path}")
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise RerunError(f"Excel として読めない: {path}({e})") from e
    try:
        if INFO_SHEET not in wb.sheetnames:
            raise RerunError(f"シート「{INFO_SHEET}」がない: {path}")
        info = {_text(r[0]): _text(r[1]) for r in wb[INFO_SHEET].iter_rows(values_only=True) if len(r) >= 2}
        flow = info.get("フロー名", "")
        if not flow:
            raise RerunError(f"シート「{INFO_SHEET}」にフロー名がない: {path}")
    finally:
        wb.close()
    try:
        rows = _read_sheet(path, CASE_SHEET, CASE_COLUMNS + [FILE_COLUMN])
    except _Mistake as e:
        raise RerunError(f"{path.name}: {e}") from e
    return flow, rows


def cases_from_result(rows: list[tuple[int, dict[str, str]]], shape: FlowShape, where: str) -> list[Case]:
    return _to_cases(rows, shape, where, file_of=lambda cells: cells[FILE_COLUMN].strip())


def _read_sheet(path: Path, sheet: str, columns: list[str]) -> list[tuple[int, dict[str, str]]]:
    """1行目の見出しで列を探し、2行目からを「行番号, 列名 → 文字」で返す。何も書いていない行は飛ばす。"""
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise _Mistake(f"Excel として読めない({e})") from e
    try:
        if sheet not in wb.sheetnames:
            raise _Mistake(f"シート「{sheet}」がない")
        it = wb[sheet].iter_rows(values_only=True)
        header = [_text(v).strip() for v in next(it, ())]
        missing = [c for c in columns if c not in header]
        if missing:
            raise _Mistake(f"シート「{sheet}」の1行目に列がない: {', '.join(missing)}")
        index = {c: header.index(c) for c in columns}
        rows = []
        for n, values in enumerate(it, start=2):
            cells = {c: _text(values[i]) if i < len(values) else "" for c, i in index.items()}
            if any(v.strip() for v in cells.values()):
                rows.append((n, cells))
        return rows
    finally:
        wb.close()


def _text(value: Any) -> str:
    """セルの値を、書いたとおりの文字にする(Excel が数値や日付に変えていても文字に戻す)。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime.datetime):
        return value.date().isoformat() if value.time() == datetime.time() else value.isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    return str(value).replace("\r\n", "\n")


def _to_cases(rows, shape: FlowShape, where: str, file_of) -> list[Case]:
    cases: list[Case] = []
    seen: set[tuple[str, str]] = set()
    for n, cells in rows:
        no = cells["No."].strip()
        case = Case(file_of(cells), no or f"(No. なし {n} 行目)", description=cells["説明"],
                    written={c: cells[c] for c in WRITTEN_COLUMNS})
        try:
            _fill(case, cells, shape)
            if (case.file, case.no) in seen:
                raise _Mistake(f"No.「{case.no}」が同じテスト要件ファイルの中で重複している")
        except _Mistake as e:
            case.error = f"書き間違い({where} の {n} 行目): {e}"
        seen.add((case.file, case.no))
        cases.append(case)
    return cases


def _fill(case: Case, cells: dict[str, str], shape: FlowShape) -> None:
    if not cells["No."].strip():
        raise _Mistake("No. がない")
    case.inputs = _yaml_cell(cells["入力"], "入力", dict, {})
    _check_inputs(case.inputs, shape)
    t = cells["タイムアウト(秒)"].strip()
    if t:
        try:
            case.timeout = float(t)
        except ValueError:
            raise _Mistake("タイムアウト(秒) は正の秒数で書く") from None
        if case.timeout <= 0:
            raise _Mistake("タイムアウト(秒) は正の秒数で書く")
    case.auto_checks = _yaml_cell(cells["自動確認事項"], "自動確認事項", list, [])
    for item in case.auto_checks:
        _check_item(item, shape)
    lines = [line.strip() for line in cells["手動確認事項"].splitlines() if line.strip()]
    case.manual_checks = [_MANUAL_NUMBER.sub("", line, count=1) for line in lines]


def _yaml_cell(text: str, column: str, kind: type, empty: Any) -> Any:
    if not text.strip():
        return empty
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise _Mistake(f"{column} の YAML が読めない({e})") from e
    if not isinstance(value, kind):
        form = "「項目名: 値」を1行に1項目" if kind is dict else "「- target: …」の項目を並べる形"
        raise _Mistake(f"{column} は{form}で書く")
    _reject_empty_values(value, column)
    return value


def _reject_empty_values(value: Any, where: str) -> None:
    """項目名だけで値のない項目は書き間違い(7.1節)。"""
    if value is None:
        raise _Mistake(f"値を何も書いていない項目がある({where})")
    if isinstance(value, dict):
        for k, v in value.items():
            _reject_empty_values(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value, start=1):
            _reject_empty_values(v, f"{where} の {i} 番目")


# ---- 中身のチェック ----

def _check_inputs(inputs: dict[str, Any], shape: FlowShape) -> None:
    """送る前に確かめるのは、存在しない入力項目名だけ(7.1節)。ほかはそのまま Dify に送る。"""
    for name in inputs:
        if name not in shape.inputs:
            raise _Mistake(f"存在しない入力項目名: {name}")


def is_file_ref(value: Any) -> bool:
    """「file: パス」か「url: URL」の書き方か(7.1節)。それ以外の書き方は、書いたとおりに Dify に送る。"""
    return isinstance(value, dict) and len(value) == 1 and (
        isinstance(value.get("file"), str) or isinstance(value.get("url"), str))


def _check_item(item: Any, shape: FlowShape) -> None:
    if not isinstance(item, dict):
        raise _Mistake("自動確認事項の項目は「target: と条件」か「custom: 関数名」で書く")
    if "custom" in item:
        if set(item) != {"custom"} or not isinstance(item["custom"], str):
            raise _Mistake("custom の項目には custom: 関数名 だけを書く")
        return
    if "target" not in item:
        raise _Mistake(f"自動確認事項の項目に target がない: {item}")
    target = item["target"]
    conds = [k for k in item if k != "target"]
    unknown = [c for c in conds if c not in CONDITIONS]
    if unknown:
        raise _Mistake(f"知らない条件: {', '.join(map(str, unknown))}")
    if len(conds) != 1:
        raise _Mistake(f"条件は1項目に1つだけ書く(target: {target})")
    cond, expected = conds[0], item[conds[0]]
    _check_target(target, cond, shape)
    _check_expected(target, cond, expected)


def _check_target(target: Any, cond: str, shape: FlowShape) -> None:
    if not isinstance(target, str):
        raise _Mistake(f"target の書き方が違う: {target}")
    if target.startswith("outputs."):
        name = target[len("outputs."):]
        if name not in shape.outputs:
            raise _Mistake(f"存在しない出力項目名: {name}")
        return
    if target in STRING_TARGETS:
        allowed = STRING_CONDITIONS
    elif target in NUMBER_TARGETS:
        allowed = NUMBER_CONDITIONS
    else:
        raise _Mistake(f"知らない target: {target}")
    if cond not in allowed:
        raise _Mistake(f"target: {target} に {cond} は使えない")


def _check_expected(target: str, cond: str, expected: Any) -> None:
    def bad(what: str) -> _Mistake:
        return _Mistake(f"{cond} には{what}を書く(target: {target})")

    if cond == "one_of" and not isinstance(expected, list):
        raise bad("値のリスト")
    if cond in ("contains", "not_contains") and not isinstance(expected, str):
        raise bad("文字列")
    if cond == "regex":
        if not isinstance(expected, str):
            raise bad("正規表現の文字列")
        try:
            re.compile(expected)
        except re.error as e:
            raise _Mistake(f"regex の正規表現が正しくない: {e}") from e
    if cond in ("not_empty", "is_json") and not isinstance(expected, bool):
        raise bad(" true か false ")
    if cond == "type" and expected not in TYPES:
        raise bad(f" {' / '.join(sorted(TYPES))} のどれか")
    if cond in ("min_length", "max_length") and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 0):
        raise bad(" 0 以上の整数")
    if cond in ("min", "max") and (isinstance(expected, bool) or not isinstance(expected, (int, float))):
        raise bad("数値")
