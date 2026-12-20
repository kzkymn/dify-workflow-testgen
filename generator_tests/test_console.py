import httpx
import pytest

from generator.console import ConsoleClient, ConsoleError


def make_client(handler):
    return ConsoleClient("http://h", transport=httpx.MockTransport(handler))


def ok_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/console/api/login":
        return httpx.Response(
            200,
            json={"result": "success"},
            headers=[("set-cookie", "access_token=a; Path=/"), ("set-cookie", "csrf_token=c1; Path=/")],
        )
    assert request.headers.get("X-CSRF-Token") == "c1"
    if path == "/console/api/apps/app1/export":
        assert request.url.params["include_secret"] == "false"
        return httpx.Response(200, json={"data": "app:\n  mode: workflow\n"})
    if path == "/console/api/files/support-type":
        return httpx.Response(200, json={"allowed_extensions": ["PDF", "txt", "pdf"]})
    return httpx.Response(404)


def test_login_export_and_document_extensions():
    c = make_client(ok_handler)
    c.login("u@example.com", "pw")
    assert c.export_dsl("app1") == "app:\n  mode: workflow\n"
    assert c.document_extensions() == ["pdf", "txt"]


def test_login_failure_raises():
    c = make_client(lambda r: httpx.Response(401, json={"message": "bad"}))
    with pytest.raises(ConsoleError, match="401"):
        c.login("u", "p")


def test_export_unexpected_shape_raises():
    def handler(request):
        if request.url.path == "/console/api/login":
            return httpx.Response(200, headers=[("set-cookie", "csrf_token=c1; Path=/")])
        return httpx.Response(200, json={"unexpected": 1})

    c = make_client(handler)
    c.login("u", "p")
    with pytest.raises(ConsoleError):
        c.export_dsl("app1")


def test_connection_error_raises():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ConsoleError, match="接続"):
        make_client(handler).login("u", "p")
