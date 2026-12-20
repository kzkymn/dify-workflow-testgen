import pytest

from generator.config import (
    FlowListError,
    load_env,
    load_flows,
    parse_develop_url,
    resolve_urls,
    select_flows,
)


def write_csv(tmp_path, body):
    p = tmp_path / "flows.csv"
    p.write_text(body, encoding="utf-8")
    return p


HEADER = "name,develop_url,api_key_env,dsl_file\n"


def test_load_flows_reads_rows_and_resolves_dsl_path(tmp_path):
    p = write_csv(tmp_path, HEADER + "flow1,http://h/app/abc/develop,KEY1,dsl/flow1.yml\nflow2,http://h/app/def/develop,KEY2,\n")
    flows = load_flows(p)
    assert [f.name for f in flows] == ["flow1", "flow2"]
    assert flows[0].dsl_file == tmp_path / "dsl" / "flow1.yml"
    assert flows[1].dsl_file is None
    assert flows[0].api_key_env == "KEY1"


def test_load_flows_accepts_japanese_name(tmp_path):
    p = write_csv(tmp_path, HEADER + "検索_フロー,http://h/app/abc/develop,KEY1,\n")
    assert load_flows(p)[0].name == "検索_フロー"


@pytest.mark.parametrize("name", ["Flow1", "1flow", "flow-1", "flow 1", ""])
def test_load_flows_rejects_invalid_name(tmp_path, name):
    p = write_csv(tmp_path, HEADER + f"{name},http://h/app/abc/develop,KEY1,\n")
    with pytest.raises(FlowListError):
        load_flows(p)


def test_load_flows_rejects_duplicate_name(tmp_path):
    p = write_csv(tmp_path, HEADER + "flow1,http://h/app/a/develop,K,\nflow1,http://h/app/b/develop,K,\n")
    with pytest.raises(FlowListError, match="flow1"):
        load_flows(p)


def test_parse_develop_url():
    assert parse_develop_url("http://localhost/app/dcd5-6250/develop") == ("http://localhost", "dcd5-6250")
    assert parse_develop_url("https://dify.example.com:8443/app/x1/develop") == ("https://dify.example.com:8443", "x1")


def test_parse_develop_url_rejects_other_url():
    with pytest.raises(FlowListError):
        parse_develop_url("http://localhost/apps")


def test_resolve_urls_defaults_and_overrides():
    assert resolve_urls("http://h/app/a/develop", {}) == ("http://h", "http://h/v1")
    env = {"DIFY_CONSOLE_URL": "http://c/", "DIFY_API_URL": "http://api/v1/"}
    assert resolve_urls("http://h/app/a/develop", env) == ("http://c", "http://api/v1")


def test_load_env_real_environment_wins(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("A=from_file\nB=from_file\n", encoding="utf-8")
    monkeypatch.setenv("B", "from_env")
    env = load_env(tmp_path)
    assert env["A"] == "from_file"
    assert env["B"] == "from_env"


def test_load_env_without_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ONLY_ENV", "x")
    assert load_env(tmp_path)["ONLY_ENV"] == "x"


def test_select_flows_by_name(tmp_path):
    p = write_csv(tmp_path, HEADER + "flow1,http://h/app/a/develop,K,\nflow2,http://h/app/b/develop,K,\n")
    flows = load_flows(p)
    assert [f.name for f in select_flows(flows, [])] == ["flow1", "flow2"]
    assert [f.name for f in select_flows(flows, ["flow2"])] == ["flow2"]
    with pytest.raises(FlowListError, match="nope"):
        select_flows(flows, ["nope"])
