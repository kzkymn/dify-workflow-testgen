import hashlib

import pytest

from generator.dsl import DslError, parse_dsl

DSL = """\
app:
  mode: workflow
  name: Flow One
kind: app
version: 0.5.0
workflow:
  graph:
    nodes:
    - id: '1'
      data:
        type: start
        variables:
        - variable: input_1
          label: input_1
          type: text-input
          required: true
          max_length: 256
          options: []
        - variable: input_2
          label: input_2
          type: select
          required: false
          options: [A, B]
        - variable: input_3
          label: input_3
          type: file
          required: false
          allowed_file_types: [document]
    - id: '2'
      data:
        type: code
    - id: '3'
      data:
        type: end
        outputs:
        - variable: output_1
          value_selector: ['2', a]
          value_type: string
        - variable: output_2
          value_selector: ['2', b]
"""


def test_parse_dsl_reads_app_inputs_outputs_and_hash():
    d = parse_dsl(DSL)
    assert d.app_name == "Flow One"
    assert d.mode == "workflow"
    assert [i.variable for i in d.inputs] == ["input_1", "input_2", "input_3"]
    first = d.inputs[0]
    assert (first.type, first.required, first.max_length, first.options) == ("text-input", True, 256, [])
    assert d.inputs[1].options == ["A", "B"]
    assert d.inputs[2].allowed_file_types == ["document"]
    assert [(o.variable, o.value_type) for o in d.outputs] == [("output_1", "string"), ("output_2", "不明")]
    assert d.sha256 == hashlib.sha256(DSL.encode("utf-8")).hexdigest()


def test_parse_dsl_hash_uses_given_bytes():
    raw = DSL.encode("utf-8")
    assert parse_dsl(DSL, raw=raw).sha256 == hashlib.sha256(raw).hexdigest()


def test_parse_dsl_rejects_non_workflow():
    with pytest.raises(DslError, match="ワークフロー"):
        parse_dsl(DSL.replace("mode: workflow", "mode: advanced-chat"))


def test_parse_dsl_rejects_broken_yaml():
    with pytest.raises(DslError):
        parse_dsl("app: [")


def test_parse_dsl_merges_outputs_of_several_end_nodes():
    extra = """\
    - id: '4'
      data:
        type: end
        outputs:
        - variable: output_1
          value_selector: ['2', a]
          value_type: number
        - variable: output_3
          value_selector: ['2', c]
          value_type: array[string]
"""
    d = parse_dsl(DSL + extra)
    assert [(o.variable, o.value_type) for o in d.outputs] == [
        ("output_1", "不明"),
        ("output_2", "不明"),
        ("output_3", "array[string]"),
    ]


# ---- カバレージの分母(10章) ----

COVERAGE_DSL = """\
app: {mode: workflow, name: f}
workflow:
  graph:
    nodes:
    - {id: s, type: custom, data: {type: start, title: 開始, variables: []}}
    - id: if1
      type: custom
      data:
        type: if-else
        title: 分岐
        cases:
        - {case_id: c1, logical_operator: and, conditions: []}
        - {case_id: c2, logical_operator: and, conditions: []}
    - {id: old_if, type: custom, data: {type: if-else, title: 古い分岐, logical_operator: and, conditions: []}}
    - id: qc
      type: custom
      data:
        type: question-classifier
        title: 分類
        classes: [{id: k1, name: 果物}, {id: k2, name: その他}]
    - {id: code1, type: custom, data: {type: code, title: 失敗しうる, error_strategy: fail-branch}}
    - {id: code2, type: custom, data: {type: code, title: 既定値, error_strategy: default-value}}
    - {id: it, type: custom, data: {type: iteration, title: 繰り返し}}
    - {id: it_start, type: custom-iteration-start, parentId: it, data: {type: iteration-start, title: ''}}
    - {id: it_body, type: custom, parentId: it, data: {type: template-transform, title: 中, iteration_id: it}}
    - {id: lp_start, type: custom-loop-start, data: {type: loop-start, title: ''}}
    - {id: note1, type: custom-note, data: {type: '', title: ''}}
    - {id: e, type: custom, data: {type: end, title: 終了, outputs: []}}
"""


def test_coverage_nodes_skip_notes_and_iteration_loop_start_marks():
    app = parse_dsl(COVERAGE_DSL)
    assert [(n.id, n.title) for n in app.nodes] == [
        ("s", "開始"), ("if1", "分岐"), ("old_if", "古い分岐"), ("qc", "分類"), ("code1", "失敗しうる"),
        ("code2", "既定値"), ("it", "繰り返し"), ("it_body", "中"), ("e", "終了")]


def test_coverage_branches_from_if_else_classifier_and_fail_branch():
    app = parse_dsl(COVERAGE_DSL)
    assert [(b.node_id, b.branch_id, b.label) for b in app.branches] == [
        ("if1", "c1", "IF"), ("if1", "c2", "ELIF 1"), ("if1", "false", "ELSE"),
        # cases のない古い書き方の if-else は、true / false の2本
        ("old_if", "true", "IF"), ("old_if", "false", "ELSE"),
        ("qc", "k1", "果物"), ("qc", "k2", "その他"),
        ("code1", "source", "成功"), ("code1", "fail-branch", "失敗"),
    ]
    assert all(b.node_title for b in app.branches)
