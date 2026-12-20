"""テスト結果の Excel、テキストのログ、コンソールの要約(仕様書 8.2〜8.5節)。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .cases import CASE_SHEET

# テスト要件ファイルの列 → テストの結果の列の順(8.4節)
COLUMNS = ["No.", "テスト要件ファイル", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項",
           "出力", "Dify 実行状態", "エラー文", "テスト結果", "理由", "最終確認"]
WIDTHS = [8, 16, 40, 30, 10, 40, 40, 60, 14, 40, 10, 40, 10]
# やり直し(8.6節)で読み直す列。Excel が数値や日付に変えないよう、書式を文字列にする
TEXT_COLUMNS = 7
CELL_LIMIT = 32767
TRUNCATED = "(全文はログを参照)"


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        # リストもキーの下に字下げして書く(テスト要件ファイルと同じ見た目にする)
        return super().increase_indent(flow, False)

    def analyze_scalar(self, scalar):
        # PyYAML は、行末に空白がある複数行の文字列を | で書かない(YAML としては書ける)。
        # LLM の出力は Markdown の改行(行末の空白2つ)をよく含むので、| で書けるようにする
        analysis = super().analyze_scalar(scalar)
        if analysis.multiline and all(c in "\n\t" or c.isprintable() for c in scalar):
            analysis.allow_block = True
        return analysis


def _str_representer(dumper: yaml.SafeDumper, value: str):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str_representer)


def to_yaml(value: dict[str, Any]) -> str:
    """入力・出力を、テスト要件ファイルと同じ YAML の形にする。空なら空欄。"""
    if not value:
        return ""
    text = yaml.dump(value, Dumper=_Dumper, allow_unicode=True, sort_keys=False,
                     default_flow_style=False, width=10**9)
    if text.endswith("\n...\n"):
        text = text[: -len("...\n")]
    # 末尾の改行は、値の一部でないときだけ取る(値が改行で終わるときは、その改行が値を表す)
    if yaml.safe_load(text.rstrip("\n")) == value:
        text = text.rstrip("\n")
    return text


def fit_cell(text: str) -> str:
    """Excel のセルに入りきらない内容は、入るところまで書いて、ログを参照するよう書き添える。"""
    if len(text) <= CELL_LIMIT:
        return text
    return text[: CELL_LIMIT - len(TRUNCATED)] + TRUNCATED


def _dify_state(r) -> str:
    if r.response is None:
        return ""
    return str(r.response.http_status) if r.response.rejected else (r.response.run_status or "")


def _error_text(r) -> str:
    if r.response is None:
        return ""
    if r.response.rejected:
        code, msg = r.response.error_code, r.response.error_message
        return f"{code}: {msg}" if code else msg
    return r.response.error_message


def _reason(r) -> str:
    if r.result == "failed":
        return "\n".join(r.failures)
    if r.result == "error":
        return r.error or ""
    return ""


def _final(r) -> str:
    """最終確認欄(8.2節)。手動確認があれば空欄。"""
    if r.case.manual_checks:
        return ""
    return {"passed": "○", "failed": "×"}.get(r.result or "", "")


def build_rows(records: list) -> list[list[Any]]:
    rows = []
    for r in records:
        written = r.case.written
        rows.append([
            r.case.no,
            r.case.file,
            written.get("入力", ""),
            r.case.description,
            written.get("タイムアウト(秒)", ""),
            written.get("自動確認事項", ""),
            "\n".join(f"{i}. {m}" for i, m in enumerate(r.case.manual_checks, start=1)),
            to_yaml(r.response.outputs) if r.response is not None else "",
            _dify_state(r),
            _error_text(r),
            r.result or "",
            _reason(r),
            _final(r),
        ])
    return rows


COVERAGE_SHEET = "カバレージ詳細"
COVERAGE_COLUMNS = ["種類", "ノード名", "ノード ID", "分岐", "通ったテスト"]
NOT_PASSED = "未通過"


def _passed_by(records: list) -> tuple[dict[str, list[str]], dict[tuple[str, str], list[str]]]:
    nodes: dict[str, list[str]] = {}
    branches: dict[tuple[str, str], list[str]] = {}
    for r in records:
        if r.trace is None:
            continue
        for n in sorted(r.trace.nodes):
            nodes.setdefault(n, []).append(r.case.test_id)
        for b in sorted(r.trace.branches):
            branches.setdefault(b, []).append(r.case.test_id)
    return nodes, branches


def coverage_rows(client: Any, records: list) -> list[list[str]]:
    """シート「カバレージ詳細」の行(10章)。分母は生成時に DSL から数えたもの。"""
    nodes, branches = _passed_by(records)
    rows = [["ノード", n["title"], n["id"], "", "\n".join(nodes.get(n["id"], [])) or NOT_PASSED]
            for n in client.COVERAGE_NODES]
    rows += [["分岐", b["node_title"], b["node_id"], b["label"],
              "\n".join(branches.get((b["node_id"], b["branch_id"]), [])) or NOT_PASSED]
             for b in client.COVERAGE_BRANCHES]
    return rows


def coverage_counts(client: Any, records: list) -> tuple[int, int, int, int]:
    """(通ったノード, ノード, 通った分岐, 分岐)。分母にないものは数えない。"""
    nodes, branches = _passed_by(records)
    passed_nodes = sum(1 for n in client.COVERAGE_NODES if n["id"] in nodes)
    passed_branches = sum(1 for b in client.COVERAGE_BRANCHES if (b["node_id"], b["branch_id"]) in branches)
    return passed_nodes, len(client.COVERAGE_NODES), passed_branches, len(client.COVERAGE_BRANCHES)


def coverage_ratio(passed: int, total: int, none: str = "なし") -> str:
    """`83%(10/12)` の形。割合は切り捨てる(1つでも通っていなければ 100% にしない)。"""
    if total == 0:
        return none
    return f"{passed * 100 // total}%({passed}/{total})"


def coverage_values(client: Any, records: list) -> tuple[str, str]:
    """(ノードのカバレージ, 分岐のカバレージ)。実行情報とコンソールの要約で同じ書き方にする。"""
    pn, n, pb, b = coverage_counts(client, records)
    return coverage_ratio(pn, n), coverage_ratio(pb, b, none="分岐なし")


def _write_coverage_sheet(wb: Workbook, client: Any, records: list) -> None:
    ws = wb.create_sheet(COVERAGE_SHEET)
    ws.append(COVERAGE_COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    wrap = Alignment(wrap_text=True, vertical="top")
    mark = PatternFill("solid", fgColor="FFE0E0")
    for row in coverage_rows(client, records):
        ws.append(row)
        for cell in ws[ws.max_row]:
            cell.alignment = wrap
            cell.number_format = "@"
            if row[-1] == NOT_PASSED:
                cell.fill = mark
    for col, width in zip("ABCDE", [8, 30, 40, 16, 40]):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"


def write_excel(path: Path, client: Any, records: list, run_at: str, coverage: bool = False) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = CASE_SHEET
    ws.append(COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    wrap = Alignment(wrap_text=True, vertical="top")
    for row in build_rows(records):
        ws.append([fit_cell(v) if isinstance(v, str) else v for v in row])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
            if cell.column <= TEXT_COLUMNS:
                cell.number_format = "@"
    for i, width in enumerate(WIDTHS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = width
    ws.freeze_panes = "A2"
    dv = DataValidation(type="list", formula1='"○,×"', allow_blank=True)
    ws.add_data_validation(dv)
    last = ws.cell(1, len(COLUMNS)).column_letter
    dv.add(f"{last}2:{last}{max(len(records) + 1, 2)}")

    info = wb.create_sheet("実行情報")
    for key, value in [("実行日時", run_at), ("フロー名", client.NAME), ("Dify 上のアプリ名", client.APP_NAME),
                       ("Dify の URL", client.DEVELOP_URL), ("DSL のハッシュ", client.DSL_SHA256),
                       ("呼び出し方", "streaming" if coverage else "blocking")]:
        info.append([key, value])
    if coverage:
        node_value, branch_value = coverage_values(client, records)
        info.append(["ノードのカバレージ", node_value])
        info.append(["分岐のカバレージ", branch_value])
    info.column_dimensions["A"].width = 18
    info.column_dimensions["B"].width = 70
    if coverage:
        _write_coverage_sheet(wb, client, records)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_log(path: Path, client: Any, records: list, run_at: str) -> None:
    """全ケースの実行結果を、省略せずに書く(8.5節)。"""
    out = [f"実行日時: {run_at}", f"フロー名: {client.NAME}", ""]
    for r in records:
        out += [
            f"==== {r.case.test_id} ====",
            f"テスト要件ファイル: {r.case.file}",
            f"No.: {r.case.no}",
            f"テスト結果: {r.result or ''}",
            "理由:",
            _indent(_reason(r)),
            "送った入力:",
            _indent(json.dumps(r.sent_inputs, ensure_ascii=False, indent=2)),
        ]
        if r.response is None:
            out.append("Dify の応答: なし")
        else:
            out += [f"Dify の応答(HTTP {r.response.http_status}):",
                    _indent(json.dumps(r.response.body, ensure_ascii=False, indent=2))]
        out.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")


def _indent(text: str) -> str:
    return "\n".join("  " + line for line in text.splitlines()) if text else "  (なし)"


def summary_lines(records: list, excel_paths: list[Path], coverage: bool = False) -> list[str]:
    counts = Counter(r.result for r in records)
    lines = [f"passed: {counts['passed']}件 / failed: {counts['failed']}件 / error: {counts['error']}件"]
    errors = [r for r in records if r.result == "error"]
    if errors:
        lines.append("error になったケース:")
        lines += [f"  {r.client.NAME} {r.case.test_id}: {r.error or ''}" for r in errors]
    manual = Counter(r.client.NAME for r in records if r.case.manual_checks)
    detail = "、".join(f"{name}: {n}件" for name, n in manual.items())
    lines.append(f"手動確認が必要なケース: {sum(manual.values())}件" + (f"({detail})" if detail else ""))
    if coverage:
        by_flow: dict[str, list] = {}
        for r in records:
            by_flow.setdefault(r.client.NAME, []).append(r)
        for name, recs in by_flow.items():
            node_value, branch_value = coverage_values(recs[0].client, recs)
            branch_part = branch_value if branch_value == "分岐なし" else f"分岐 {branch_value}"
            lines.append(f"カバレージ({name}): ノード {node_value}、{branch_part}")
    if excel_paths:
        more = " ほか" if len(excel_paths) > 1 else ""
        lines.append(f"テスト結果: {_display(excel_paths[0])}{more}")
    return lines


def _display(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()
