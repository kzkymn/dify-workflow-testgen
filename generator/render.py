"""生成するファイルを書く(仕様書 6章・6.1節・6.2節)。

上書きの扱い(6.2節):
- conftest.py、tests/test_<名前>.py、lib/ 以下(custom_checks.py を除く)、_template.xlsx は上書きする
- custom_checks.py は上書きしない(なければ作る)
- _ で始まらない .xlsx と reports/ には触らない
"""
from __future__ import annotations

import pprint
import shutil
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from .dsl import AppDefinition, InputDef
from .runtime.cases import CASE_COLUMNS, CASE_SHEET

GENERATOR_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = GENERATOR_DIR / "runtime"

_env = Environment(
    loader=FileSystemLoader(GENERATOR_DIR / "templates", encoding="utf-8"),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
)
_env.filters["py"] = lambda v: pprint.pformat(v, sort_dicts=False, width=100)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def install_runtime(out_dir: Path) -> None:
    """共通部品を lib/ にコピーし、conftest.py を書く。"""
    out_dir = Path(out_dir)
    lib = out_dir / "lib"
    for src in RUNTIME_DIR.rglob("*"):
        if "__pycache__" in src.parts or not src.is_file():
            continue
        dest = lib / src.relative_to(RUNTIME_DIR)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    _write(out_dir / "conftest.py", _env.get_template("conftest.py.j2").render())


TARGET_NOTES = [
    ("run_status", "実行状態(succeeded / partial-succeeded / failed / stopped / paused)"),
    ("error_message", "Dify が返したエラー文"),
    ("http_status", "実行前に拒否されたときの HTTP の番号"),
    ("error_code", "実行前に拒否されたときの理由の種類(invalid_param など)"),
    ("elapsed_time", "実行にかかった時間(秒)"),
    ("total_tokens", "使ったトークン数"),
]

# 記入例に書く、入力の型ごとの固定値(6.1節)。select は DSL の選択肢の1つ目
EXAMPLE_INPUT_VALUES = {
    "text-input": "テキスト",
    "paragraph": "テキスト",
    "select": "テキスト",
    "number": 1,
    "checkbox": True,
    "json_object": {},
    "file": {"file": "files/sample.pdf"},
    "file-list": [{"file": "files/sample.pdf"}],
}


def _example_value(i: InputDef):
    if i.type == "select" and i.options:
        return i.options[0]
    return EXAMPLE_INPUT_VALUES.get(i.type, "テキスト")


def _example_type(value_type: str) -> str | None:
    """出力の型から、type の条件に書く JSON の型を決める。決まらなければ None。"""
    if value_type in ("string", "secret"):
        return "string"
    if value_type in ("number", "integer"):
        return "number"
    if value_type == "boolean":
        return "boolean"
    if value_type in ("object", "file"):
        return "object"
    if value_type.startswith("array"):
        return "array"
    return None


class _IndentDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def _dump(value) -> str:
    return yaml.dump(value, Dumper=_IndentDumper, allow_unicode=True, sort_keys=False,
                     default_flow_style=False, width=10**9).rstrip("\n")


def example_row(app: AppDefinition) -> dict[str, str]:
    """記入例の行(6.1節)。そのフローの項目名で、値は型ごとの固定値。"""
    checks: list[dict] = [{"target": "run_status", "equals": "succeeded"}]
    for o in app.outputs:
        json_type = _example_type(o.value_type)
        checks.append({"target": f"outputs.{o.variable}", "type": json_type} if json_type
                      else {"target": f"outputs.{o.variable}", "not_empty": True})
    first = app.outputs[0].variable if app.outputs else None
    inputs = {i.variable: _example_value(i) for i in app.inputs}
    return {
        "No.": "1",
        "入力": _dump(inputs) if inputs else "",
        "説明": "記入例(値は意味のない仮の値。書き換えて使う)",
        "タイムアウト(秒)": "",
        "自動確認事項": _dump(checks),
        "手動確認事項": f"出力 {first} の内容が、入力に対して妥当であること" if first
                  else "出力の内容が、入力に対して妥当であること",
    }


def _input_rows(app: AppDefinition) -> list[list[str]]:
    rows = []
    for i in app.inputs:
        if i.type == "file":
            how = "「file: パス」か「url: URL」で書く"
        elif i.type == "file-list":
            how = "「- file: パス」か「- url: URL」を並べて書く"
        elif i.options:
            how = ", ".join(map(str, i.options)) + " のどれか1つを書く"
        else:
            how = ""
        rows.append([i.variable, i.type, "必須" if i.required else "任意",
                     str(i.max_length) if i.max_length else "",
                     ", ".join(map(str, i.options)) if i.options else "",
                     ", ".join(i.allowed_file_types) if i.allowed_file_types else "", how])
    return rows


def write_template(path: Path, name: str, app: AppDefinition) -> None:
    """テンプレート _template.xlsx(6.1節)。シート「ケース」と「書き方」。"""
    wb = Workbook()
    ws = wb.active
    ws.title = CASE_SHEET
    ws.append(CASE_COLUMNS)
    row = example_row(app)
    ws.append([row[c] for c in CASE_COLUMNS])
    bold, wrap = Font(bold=True), Alignment(wrap_text=True, vertical="top")
    for cell in ws[1]:
        cell.font = bold
    for i, width in enumerate([8, 40, 30, 10, 40, 40], start=1):
        letter = ws.cell(1, i).column_letter
        ws.column_dimensions[letter].width = width
        # Excel が日付や数値に自動で変えないよう、列の書式を文字列にする
        ws.column_dimensions[letter].number_format = "@"
        ws.cell(2, i).number_format = "@"
        ws.cell(2, i).alignment = wrap
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("書き方")
    guide.append([f"フロー {name} のテスト要件ファイルのテンプレート(生成プログラムが作成。直接編集しない。再実行すると上書きされる)"])
    guide.append([f"Dify 上のアプリ名: {app.app_name}"])
    guide.append(["使い方:このファイルを同じディレクトリにコピーし、_ で始まらない名前を付ける(例:正常系.xlsx)。"
                  "シート「ケース」の記入例の行を書き換え、ケースの数だけ行を足す。読み込むのはシート「ケース」だけ"])
    guide.append(["詳しい書き方:docs/SPEC.md 7章「テスト要件ファイルの中身」"
                  "(7.1 ケースの骨組み、7.2 自動確認事項、7.3 手動確認事項)"])
    guide.append([])
    guide.append(["入力項目"])
    guide.append(["入力項目名", "型", "必須か", "最大文字数", "選択肢", "受け付けるファイルの種類", "書き方"])
    header_rows = [guide.max_row]
    rows = _input_rows(app)
    for r in rows:
        guide.append(r)
    if not rows:
        guide.append(["(このフローには入力項目がない。「入力」は空欄にする)"])
    guide.append([])
    guide.append(["使える target(自動確認事項)"])
    guide.append(["target", "確かめる値"])
    header_rows.append(guide.max_row)
    for o in app.outputs:
        guide.append([f"outputs.{o.variable}", f"フローの出力(Dify の型: {o.value_type})"])
    for target, note in TARGET_NOTES:
        guide.append([target, note])
    for n in header_rows:
        for cell in guide[n]:
            cell.font = bold
    for i, width in enumerate([24, 16, 8, 10, 24, 20, 40], start=1):
        guide.column_dimensions[guide.cell(1, i).column_letter].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def render_flow(out_dir: Path, name: str, app: AppDefinition, *, develop_url: str, api_url: str,
                api_key_env: str, document_extensions: list[str] | None) -> None:
    out_dir = Path(out_dir)
    client_dir = out_dir / "lib" / "clients" / name
    _write(client_dir / "__init__.py", "")
    _write(client_dir / "client.py", _env.get_template("client.py.j2").render(
        name=name,
        app_name=app.app_name,
        develop_url=develop_url,
        api_url=api_url,
        api_key_env=api_key_env,
        dsl_sha256=app.sha256,
        inputs={i.variable: {"type": i.type, "required": i.required, "max_length": i.max_length,
                             "options": i.options, "allowed_file_types": i.allowed_file_types}
                for i in app.inputs},
        outputs={o.variable: o.value_type for o in app.outputs},
        coverage_nodes=[{"id": n.id, "title": n.title, "type": n.type} for n in app.nodes],
        coverage_branches=[{"node_id": b.node_id, "node_title": b.node_title, "branch_id": b.branch_id,
                            "label": b.label} for b in app.branches],
        document_extensions=document_extensions,
    ))
    custom = client_dir / "custom_checks.py"
    if not custom.exists():
        _write(custom, _env.get_template("custom_checks.py.j2").render(name=name))
    _write(out_dir / "tests" / f"test_{name}.py", _env.get_template("test_flow.py.j2").render(name=name))
    write_template(out_dir / "testcases" / name / "_template.xlsx", name, app)
