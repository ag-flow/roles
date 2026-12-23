"""setup_komodo.py face à un faux Komodo HTTP."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOML = ROOT / "deploy/komodo/roles.toml"
_spec = importlib.util.spec_from_file_location(
    "setup_komodo", ROOT / "deploy/komodo/setup_komodo.py"
)
assert _spec and _spec.loader
setup = importlib.util.module_from_spec(_spec)
sys.modules["setup_komodo"] = setup
_spec.loader.exec_module(setup)


class FakeKomodo:
    def __init__(self) -> None:
        self.variables: dict[str, dict[str, Any]] = {}
        self.syncs: dict[str, dict[str, Any]] = {}
        self.writes: list[str] = []
        self.status = 200
        self.url = ""

    def answer(self, kind: str, params: dict[str, Any]) -> Any:
        if kind == "ListVariables":
            return list(self.variables.values())
        if kind == "ListResourceSyncs":
            return [{"name": name} for name in self.syncs]
        self.writes.append(kind)
        target = self.variables if kind == "CreateVariable" else self.syncs
        target[params["name"]] = params
        return params


@pytest.fixture
def fake() -> Iterator[FakeKomodo]:
    state = FakeKomodo()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 — nom imposé par http.server
            raw = self.rfile.read(int(self.headers["content-length"]))
            body = json.loads(raw)
            ok = self.headers["x-api-key"] == "K" and self.headers["x-api-secret"] == "S"
            code = state.status if ok else 401
            self.send_response(code)
            if 300 <= code < 400:
                self.send_header("location", "http://127.0.0.1:1/ailleurs")
            self.end_headers()
            answer = state.answer(body["type"], body["params"]) if code == 200 else raw.decode()
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def _answers(item: Any) -> str:
    return "mot-de-passe-choisi" if item.is_secret else "https://roles.example.org"


def _run(fake: FakeKomodo) -> None:
    setup.run(TOML, setup.Komodo(fake.url, "K", "S"), _answers)


def test_first_run_creates_variables_and_sync(fake: FakeKomodo) -> None:
    _run(fake)

    assert len(fake.variables) == 7
    assert len(fake.variables["ROLES_POSTGRES_PASSWORD"]["value"]) == 48
    key = fake.variables["ROLES_SECRET_ENCRYPTION_KEY"]["value"]
    assert len(base64.urlsafe_b64decode(key)) == 32
    assert fake.variables["ROLES_NEXTAUTH_URL"]["value"] == "https://roles.example.org"
    public = [name for name, v in fake.variables.items() if not v["is_secret"]]
    assert public == ["ROLES_NEXTAUTH_URL"]
    assert fake.syncs["roles"]["config"] == {
        "repo": "ag-flow/roles",
        "branch": "dev",
        "resource_path": ["deploy/komodo/roles.toml"],
        "delete": False,
        "managed": False,
    }


def test_second_run_writes_nothing(fake: FakeKomodo) -> None:
    _run(fake)
    before = json.dumps(fake.variables)
    fake.writes.clear()

    _run(fake)

    assert fake.writes == []
    assert json.dumps(fake.variables) == before


def test_output_never_shows_a_secret(
    fake: FakeKomodo, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(fake)

    output = "".join(capsys.readouterr())
    assert "ROLES_POSTGRES_PASSWORD" in output
    assert not [v for v in fake.variables.values() if v["is_secret"] and v["value"] in output]


def test_rejected_input_leaves_komodo_untouched(fake: FakeKomodo) -> None:
    def refuse(item: Any) -> str:
        raise setup.SetupError("refus")

    with pytest.raises(setup.SetupError):
        setup.run(TOML, setup.Komodo(fake.url, "K", "S"), refuse)
    assert fake.writes == []


def test_wrong_key_is_reported(fake: FakeKomodo) -> None:
    with pytest.raises(setup.SetupError, match="401"):
        setup.run(TOML, setup.Komodo(fake.url, "K", "faux"), _answers)


def test_http_error_never_quotes_the_request(fake: FakeKomodo) -> None:
    fake.status = 500
    with pytest.raises(setup.SetupError) as exc:
        setup.Komodo(fake.url, "K", "S").call("write", "CreateVariable", {"value": "secret-x"})
    assert "secret-x" not in str(exc.value)


def test_redirect_is_not_followed(fake: FakeKomodo) -> None:
    fake.status = 302
    with pytest.raises(setup.SetupError, match="302"):
        setup.Komodo(fake.url, "K", "S").call("read", "ListVariables", {})


@pytest.mark.parametrize(
    "environment",
    ["A = [[A]]", "# openssl rand -hex 8; rm x\nA = [[A]]", "# openssl rand -hex 8\nA = x[[a]]"],
)
def test_unclear_reference_is_refused(environment: str) -> None:
    with pytest.raises(setup.SetupError):
        setup.parse_environment(environment)


@pytest.mark.parametrize("value", ["", "a b", "x$HOME", 'x"y', "x#y"])
def test_value_unsafe_for_dotenv_is_refused(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: value)
    with pytest.raises(setup.SetupError):
        setup.ask(setup.Wanted("A", "demander : A"))


def test_short_password_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("getpass.getpass", lambda _: "court")
    with pytest.raises(setup.SetupError):
        setup.ask(setup.Wanted("A", "demander secret : A"))
