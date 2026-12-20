import ast
import shutil

from openpyxl import load_workbook

import yaml

from generator.dsl import AppDefinition, BranchDef, InputDef, NodeDef, OutputDef
from generator.render import example_row, install_runtime, render_flow
from generator.runtime.cases import FlowShape, load_cases

APP = AppDefinition(
    app_name="Flow One",
    mode="workflow",
    inputs=[
        InputDef("input_1", "text-input", required=True, max_length=256),
        InputDef("input_2", "select", options=["A", "B"]),
        InputDef("input_3", "file", allowed_file_types=["document"]),
    ],
    outputs=[OutputDef("output_1", "string"), OutputDef("output_2", "不明")],
    sha256="ab" * 32,
    nodes=[NodeDef("s", "開始", "start"), NodeDef("if1", "分岐", "if-else"), NodeDef("e", "終了", "end")],
    branches=[BranchDef("if1", "分岐", "c1", "IF"), BranchDef("if1", "分岐", "false", "ELSE")],
)


def render(tmp_path, name="flow1"):
    install_runtime(tmp_path)
    render_flow(tmp_path, name, APP, develop_url="http://h/app/a/develop", api_url="http://h/v1",
                api_key_env="KEY1", document_extensions=["pdf", "txt"])


def test_generates_all_files(tmp_path):
    render(tmp_path)
    for rel in ["conftest.py", "tests/test_flow1.py", "lib/runner.py", "lib/filetypes.json",
                "lib/clients/__init__.py", "lib/clients/flow1/__init__.py", "lib/clients/flow1/client.py",
                "lib/clients/flow1/custom_checks.py", "testcases/flow1/_template.xlsx"]:
        assert (tmp_path / rel).is_file(), rel
    for rel in ["conftest.py", "tests/test_flow1.py", "lib/clients/flow1/client.py",
                "lib/clients/flow1/custom_checks.py"]:
        ast.parse((tmp_path / rel).read_text(encoding="utf-8"))


def test_client_values(tmp_path):
    render(tmp_path)
    ns: dict = {}
    exec((tmp_path / "lib/clients/flow1/client.py").read_text(encoding="utf-8"), ns)
    assert ns["NAME"] == "flow1" and ns["APP_NAME"] == "Flow One"
    assert ns["API_URL"] == "http://h/v1" and ns["API_KEY_ENV"] == "KEY1"
    assert ns["DSL_SHA256"] == "ab" * 32
    assert ns["INPUTS"]["input_3"]["type"] == "file"
    assert ns["OUTPUTS"] == {"output_1": "string", "output_2": "不明"}
    assert ns["DOCUMENT_EXTENSIONS"] == ["pdf", "txt"]
    assert ns["COVERAGE_NODES"] == [{"id": "s", "title": "開始", "type": "start"},
                                    {"id": "if1", "title": "分岐", "type": "if-else"},
                                    {"id": "e", "title": "終了", "type": "end"}]
    assert ns["COVERAGE_BRANCHES"] == [
        {"node_id": "if1", "node_title": "分岐", "branch_id": "c1", "label": "IF"},
        {"node_id": "if1", "node_title": "分岐", "branch_id": "false", "label": "ELSE"}]


def sheet_values(path, sheet):
    wb = load_workbook(path)
    return [[c if c is not None else "" for c in row] for row in wb[sheet].iter_rows(values_only=True)]


def test_template_has_case_sheet_with_example_and_guide_sheet(tmp_path):
    render(tmp_path)
    path = tmp_path / "testcases/flow1/_template.xlsx"
    cases = sheet_values(path, "テストケース")
    assert cases[0] == ["No.", "入力", "説明", "タイムアウト(秒)", "自動確認事項", "手動確認事項"]
    assert cases[1][1] == "input_1: テキスト\ninput_2: A\ninput_3:\n  file: files/sample.pdf"
    assert "仮の値" in cases[1][2]
    wb = load_workbook(path)
    assert wb["テストケース"]["B2"].number_format == "@"
    guide = "\n".join("\t".join(map(str, r)) for r in sheet_values(path, "書き方"))
    assert "docs/SPEC.md 7章" in guide
    assert "input_1\ttext-input\t必須\t256" in guide
    assert "A, B のどれか1つを書く" in guide
    assert "受け付けるファイルの種類" in guide and "document" in guide
    assert "outputs.output_1\tフローの出力(Dify の型: string)" in guide


def test_copied_template_example_row_reads_as_a_valid_case(tmp_path):
    render(tmp_path)
    shutil.copyfile(tmp_path / "testcases/flow1/_template.xlsx", tmp_path / "testcases/flow1/正常系.xlsx")
    shape = FlowShape(inputs={"input_1": "text-input", "input_2": "select", "input_3": "file"},
                      outputs=["output_1", "output_2"])
    [case] = load_cases(tmp_path / "testcases/flow1", shape)
    assert case.error is None
    assert case.test_id == "正常系/1"
    assert case.inputs == {"input_1": "テキスト", "input_2": "A", "input_3": {"file": "files/sample.pdf"}}


def test_rerun_keeps_custom_checks_and_user_files(tmp_path):
    render(tmp_path)
    custom = tmp_path / "lib/clients/flow1/custom_checks.py"
    custom.write_text("def mine(ctx):\n    pass\n", encoding="utf-8")
    user_file = tmp_path / "testcases/flow1/正常系.xlsx"
    user_file.write_bytes(b"user")
    template = tmp_path / "testcases/flow1/_template.xlsx"
    template.write_bytes(b"edited")
    render(tmp_path)
    assert custom.read_text(encoding="utf-8") == "def mine(ctx):\n    pass\n"
    assert user_file.read_bytes() == b"user"
    assert template.read_bytes() != b"edited"


def test_flow_without_inputs(tmp_path):
    install_runtime(tmp_path)
    app = AppDefinition("X", "workflow", [], [OutputDef("o", "string")], "0" * 64)
    render_flow(tmp_path, "flow2", app, develop_url="http://h/app/b/develop", api_url="http://h/v1",
                api_key_env="K", document_extensions=None)
    cases = sheet_values(tmp_path / "testcases/flow2/_template.xlsx", "テストケース")
    assert cases[1][1] == ""


def test_example_uses_flow_items_with_fixed_values():
    app = AppDefinition(
        app_name="X", mode="workflow",
        inputs=[InputDef("a", "text-input"), InputDef("b", "paragraph"), InputDef("c", "select", options=["甲", "乙"]),
                InputDef("d", "select"), InputDef("e", "number"), InputDef("f", "checkbox"),
                InputDef("g", "json_object"), InputDef("h", "file"), InputDef("i", "file-list")],
        outputs=[OutputDef("o1", "string"), OutputDef("o2", "integer"), OutputDef("o3", "array[string]"),
                 OutputDef("o4", "file"), OutputDef("o5", "不明")],
        sha256="0" * 64)
    row = example_row(app)
    assert yaml.safe_load(row["入力"]) == {
        "a": "テキスト", "b": "テキスト", "c": "甲", "d": "テキスト", "e": 1, "f": True,
        "g": {}, "h": {"file": "files/sample.pdf"}, "i": [{"file": "files/sample.pdf"}]}
    assert yaml.safe_load(row["自動確認事項"]) == [
        {"target": "run_status", "equals": "succeeded"},
        {"target": "outputs.o1", "type": "string"},
        {"target": "outputs.o2", "type": "number"},
        {"target": "outputs.o3", "type": "array"},
        {"target": "outputs.o4", "type": "object"},
        {"target": "outputs.o5", "not_empty": True},
    ]
    assert row["手動確認事項"] == "出力 o1 の内容が、入力に対して妥当であること"
