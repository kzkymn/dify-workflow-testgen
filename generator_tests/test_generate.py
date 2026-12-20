import generate
from generator.console import ConsoleError

DSL = """\
app: {mode: workflow, name: Flow One}
workflow:
  graph:
    nodes:
    - data:
        type: start
        variables: [{variable: q, type: text-input, required: true}]
    - data:
        type: end
        outputs: [{variable: answer, value_selector: [a, b], value_type: string}]
"""


class FakeConsole:
    def __init__(self, base_url, fail_login=False, fail_export=(), calls=None):
        self.base_url = base_url
        self.fail_login = fail_login
        self.fail_export = fail_export
        self.calls = calls if calls is not None else []

    def login(self, email, password):
        self.calls.append(("login", self.base_url, email))
        if self.fail_login:
            raise ConsoleError("ログインできない")

    def export_dsl(self, app_id):
        if app_id in self.fail_export:
            raise ConsoleError("取得できない")
        return DSL

    def document_extensions(self):
        return ["pdf"]

    def close(self):
        pass


def setup_project(tmp_path, rows, env="DIFY_CONSOLE_EMAIL=u@example.com\nDIFY_CONSOLE_PASSWORD=pw\n"):
    (tmp_path / "input" / "dsl").mkdir(parents=True)
    (tmp_path / "input" / "dsl" / "flow2.yml").write_text(DSL, encoding="utf-8")
    (tmp_path / "input" / "flows.csv").write_text("name,develop_url,api_key_env,dsl_file\n" + rows, encoding="utf-8")
    (tmp_path / ".env").write_text(env, encoding="utf-8")


ROWS = "flow1,http://h/app/a1/develop,K1,\nflow2,http://h/app/a2/develop,K2,dsl/flow2.yml\n"


def test_generates_all_flows_logging_in_once(tmp_path, capsys):
    setup_project(tmp_path, ROWS)
    calls = []
    code = generate.main([], root=tmp_path, console_factory=lambda url: FakeConsole(url, calls=calls))
    assert code == 0
    assert [c for c in calls if c[0] == "login"] == [("login", "http://h", "u@example.com")]
    for name in ("flow1", "flow2"):
        assert (tmp_path / "flow_tests" / "tests" / f"test_{name}.py").is_file()
    assert "DOCUMENT_EXTENSIONS = ['pdf']" in (tmp_path / "flow_tests/lib/clients/flow1/client.py").read_text(
        encoding="utf-8")


def test_selected_flow_only(tmp_path):
    setup_project(tmp_path, ROWS)
    assert generate.main(["flow2"], root=tmp_path, console_factory=FakeConsole) == 0
    assert not (tmp_path / "flow_tests" / "tests" / "test_flow1.py").exists()
    assert (tmp_path / "flow_tests" / "tests" / "test_flow2.py").exists()


def test_unknown_name_is_error(tmp_path, capsys):
    setup_project(tmp_path, ROWS)
    assert generate.main(["nope"], root=tmp_path, console_factory=FakeConsole) == 1
    assert "nope" in capsys.readouterr().out


def test_fallback_to_dsl_file_with_reason(tmp_path, capsys):
    setup_project(tmp_path, ROWS)
    code = generate.main([], root=tmp_path, console_factory=lambda url: FakeConsole(url, fail_login=True))
    out = capsys.readouterr().out
    # flow1 は dsl_file がないのでエラー、flow2 は DSL ファイルを使って生成する
    assert code == 1
    assert "flow2" in out and "管理画面から取得できず、DSL ファイルを使った" in out and "ログインできない" in out
    assert (tmp_path / "flow_tests" / "tests" / "test_flow2.py").exists()
    assert not (tmp_path / "flow_tests" / "tests" / "test_flow1.py").exists()
    client = (tmp_path / "flow_tests/lib/clients/flow2/client.py").read_text(encoding="utf-8")
    assert "DOCUMENT_EXTENSIONS = None" in client


def test_missing_login_info_falls_back(tmp_path, capsys):
    setup_project(tmp_path, "flow2,http://h/app/a2/develop,K2,dsl/flow2.yml\n", env="")
    assert generate.main([], root=tmp_path, console_factory=FakeConsole) == 0
    assert "DIFY_CONSOLE_EMAIL" in capsys.readouterr().out


def test_non_workflow_is_error(tmp_path, capsys):
    setup_project(tmp_path, "flow2,http://h/app/a2/develop,K2,dsl/flow2.yml\n", env="")
    (tmp_path / "input/dsl/flow2.yml").write_text(DSL.replace("workflow,", "advanced-chat,"), encoding="utf-8")
    assert generate.main([], root=tmp_path, console_factory=FakeConsole) == 1
    assert "ワークフロー" in capsys.readouterr().out
