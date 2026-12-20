"""DSL の解析:アプリ名・種類、入力項目、出力項目と型、ハッシュ、カバレージの分母(仕様書 5章・8.4節・10章)。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import yaml

UNKNOWN_TYPE = "不明"


class DslError(Exception):
    """DSL が読めない、またはワークフローではない。"""


@dataclass(frozen=True)
class InputDef:
    variable: str
    type: str
    required: bool = False
    max_length: int | None = None
    options: list[str] = field(default_factory=list)
    allowed_file_types: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class OutputDef:
    variable: str
    value_type: str


@dataclass(frozen=True)
class NodeDef:
    """カバレージの分母のノード(10章)。"""

    id: str
    title: str
    type: str


@dataclass(frozen=True)
class BranchDef:
    """カバレージの分母の分岐(10章)。branch_id は、Dify の通知と DSL の線(sourceHandle)で使われる ID。"""

    node_id: str
    node_title: str
    branch_id: str
    label: str


@dataclass(frozen=True)
class AppDefinition:
    app_name: str
    mode: str
    inputs: list[InputDef]
    outputs: list[OutputDef]
    sha256: str
    nodes: list[NodeDef] = field(default_factory=list)
    branches: list[BranchDef] = field(default_factory=list)


# 実行されないので、カバレージの分母に入れないもの(10章)
NOTE_NODE_TYPE = "custom-note"  # 付箋のメモ(ノードの外側の type に書かれる)
MARK_TYPES = ("iteration-start", "loop-start")  # 繰り返し・ループの入口の印


def parse_dsl(text: str, raw: bytes | None = None) -> AppDefinition:
    """DSL の文字列を読む。raw があれば、ハッシュはそのバイト列から計算する。"""
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise DslError(f"DSL を YAML として読めません: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("app"), dict):
        raise DslError("DSL に app の定義がありません")
    mode = doc["app"].get("mode")
    if mode != "workflow":
        raise DslError(f"ワークフローのアプリではありません(アプリの種類: {mode})")
    nodes = (((doc.get("workflow") or {}).get("graph") or {}).get("nodes")) or []
    datas = [n.get("data") or {} for n in nodes if isinstance(n, dict)]
    return AppDefinition(
        app_name=str(doc["app"].get("name", "")),
        mode=mode,
        inputs=_read_inputs(datas),
        outputs=_read_outputs(datas),
        sha256=hashlib.sha256(raw if raw is not None else text.encode("utf-8")).hexdigest(),
        nodes=_read_nodes(nodes),
        branches=_read_branches(nodes),
    )


def _executable(nodes: list) -> list[dict]:
    return [n for n in nodes if isinstance(n, dict) and n.get("type") != NOTE_NODE_TYPE
            and (n.get("data") or {}).get("type") not in MARK_TYPES]


def _read_nodes(nodes: list) -> list[NodeDef]:
    return [NodeDef(str(n.get("id")), str((n.get("data") or {}).get("title") or ""), str((n.get("data") or {}).get("type") or ""))
            for n in _executable(nodes)]


def _read_branches(nodes: list) -> list[BranchDef]:
    """パスが分かれるノードの分岐(10章)。ID は Dify の通知と DSL の線で使われるもの。"""
    out: list[BranchDef] = []
    for n in _executable(nodes):
        d = n.get("data") or {}
        nid, title = str(n.get("id")), str(d.get("title") or "")
        kind = d.get("type")
        if kind == "if-else":
            cases = d.get("cases")
            if cases:
                out += [BranchDef(nid, title, str(c.get("case_id")), "IF" if i == 0 else f"ELIF {i}")
                        for i, c in enumerate(cases)]
            else:  # cases のない古い書き方は、条件が真なら true
                out.append(BranchDef(nid, title, "true", "IF"))
            out.append(BranchDef(nid, title, "false", "ELSE"))
        elif kind == "question-classifier":
            out += [BranchDef(nid, title, str(c.get("id")), str(c.get("name") or c.get("id")))
                    for c in d.get("classes") or []]
        if d.get("error_strategy") == "fail-branch":
            out += [BranchDef(nid, title, "source", "成功"), BranchDef(nid, title, "fail-branch", "失敗")]
    return out


def _read_inputs(datas: list[dict]) -> list[InputDef]:
    inputs: list[InputDef] = []
    for data in datas:
        if data.get("type") != "start":
            continue
        for v in data.get("variables") or []:
            inputs.append(
                InputDef(
                    variable=str(v["variable"]),
                    type=str(v.get("type", "")),
                    required=bool(v.get("required", False)),
                    max_length=v.get("max_length"),
                    options=list(v.get("options") or []),
                    allowed_file_types=list(v.get("allowed_file_types") or []),
                )
            )
    return inputs


def _read_outputs(datas: list[dict]) -> list[OutputDef]:
    """終了ノードの出力。型は value_type をそのまま使う(書かれていなければ不明)。
    終了ノードが複数あり、同じ名前の出力の型が食い違う場合も不明とする。"""
    types: dict[str, str] = {}
    for data in datas:
        if data.get("type") != "end":
            continue
        for o in data.get("outputs") or []:
            name = str(o["variable"])
            vt = o.get("value_type") or UNKNOWN_TYPE
            if name in types and types[name] != vt:
                types[name] = UNKNOWN_TYPE
            else:
                types.setdefault(name, vt)
    return [OutputDef(k, v) for k, v in types.items()]
