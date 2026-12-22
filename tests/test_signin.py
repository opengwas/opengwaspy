"""Signing in to the Gateway: login, logout, auth_status and the opengwaspy command."""

from __future__ import annotations

import logging
import os
import stat
import subprocess
from pathlib import Path

import httpx
import pytest
import respx

import opengwaspy as og
from opengwaspy import cli
from opengwaspy.auth import OpenGWASToken
from opengwaspy.config import Config, ConfigError, save_dotenv, save_setting
from opengwaspy.signin import LoginError, auth_status, check_token, login, logout
from tests.fakes import make_jwt

GATEWAY_USER = "https://api.opengwas.io/ogdb/api/user"


@pytest.fixture
def settings(_no_user_settings: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The test's config file and ./.env live here; no browser opens."""
    for key in ("OPENGWAS_URL", "OPENGWAS_PROFILE", "OPENGWAS_TOKEN", "OPENGWAS_JWT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("webbrowser.open", lambda url: True)
    return _no_user_settings


@pytest.fixture(autouse=True)
def _reset_default_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("opengwaspy.client._default", None)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# Checking a pasted token


def test_check_token_accepts_an_opengwas_token() -> None:
    provider = check_token(f"  {make_jwt()}\n")
    assert isinstance(provider, OpenGWASToken)
    assert provider.expires is not None


@pytest.mark.parametrize(
    ("token", "message"),
    [
        ("", "not an OpenGWAS token"),
        ("two words", "not an OpenGWAS token"),
        ("abc", "three parts separated by dots"),
        ("a.!!!.c", "three parts separated by dots"),
        (make_jwt(aud="elsewhere.org"), "not for OpenGWAS"),
        (make_jwt(expires_in=-60), "expired at"),
    ],
)
def test_check_token_refuses(token: str, message: str) -> None:
    with pytest.raises(LoginError, match=message):
        check_token(token)


def test_check_token_takes_a_list_audience() -> None:
    assert check_token(make_jwt(aud=["x", "api.opengwas.io"]))


# login


@respx.mock
def test_login_saves_globally_and_checks_with_the_gateway(
    settings: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = make_jwt()
    route = respx.get(GATEWAY_USER).respond(json={"user": "u-1", "tier": "STANDARD"})
    opened: list[str] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("webbrowser.open", opened.append)
        mp.setattr("opengwaspy.signin._read_token", lambda: token + "\n")
        saved = login()
    assert saved == settings / "config.toml"
    assert saved.read_text() == f'jwt = "{token}"\n'
    if os.name == "posix":
        assert mode(saved) == 0o600
    assert opened == ["https://api.opengwas.io/profile/"]
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {token}"
    out = capsys.readouterr()
    assert "Saved your OpenGWAS token" in out.out and "expires at" in out.out
    assert token not in out.out + out.err + caplog.text
    # The default client now signs in with it, at the Gateway.
    client = og.get_client()
    assert client.config.base_url == "https://api.opengwas.io/ogdb"
    assert client.config.auth == OpenGWASToken(token)
    assert client.config.auth_source == str(saved)


@respx.mock
def test_login_local_writes_dotenv_and_keeps_other_lines(
    settings: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dotenv = settings / ".env"
    dotenv.write_text("OTHER=1\nOPENGWAS_TOKEN=dev-key\n# note\n")
    respx.get(GATEWAY_USER).respond(json={"user": "u"})
    token = make_jwt()
    with pytest.warns(UserWarning) as caught:
        login(local=True, token=token)
    assert dotenv.read_text() == f"OTHER=1\n# note\nOPENGWAS_JWT={token}\n"
    if os.name == "posix":
        assert mode(dotenv) == 0o600
    # settings is not in a git repository, so nothing is said about .gitignore.
    assert not [w for w in caught if "gitignore" in str(w.message)]
    assert Config.load().auth == OpenGWASToken(token)
    assert Config.load().auth_source == str(dotenv)


@respx.mock
def test_login_refused_by_the_gateway_saves_nothing(settings: Path) -> None:
    respx.get(GATEWAY_USER).respond(
        401, json={"error": "unauthorized", "message": "Please generate a new token."}
    )
    with pytest.raises(LoginError, match="refused that token: Please generate a new token"):
        login(token=make_jwt())
    assert not (settings / "config.toml").exists()


@respx.mock
def test_login_saves_when_the_gateway_cannot_be_reached(settings: Path) -> None:
    respx.get(GATEWAY_USER).mock(side_effect=httpx.ConnectError("down"))
    with (
        pytest.MonkeyPatch.context() as mp,
        pytest.warns(UserWarning, match="could not reach"),
    ):
        mp.setattr("time.sleep", lambda s: None)
        mp.setattr("opengwaspy.transport.time.sleep", lambda s: None, raising=False)
        login(token=make_jwt())
    assert (settings / "config.toml").exists()


@respx.mock
def test_login_checks_against_the_configured_url(
    settings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENGWAS_URL", "https://test.api.opengwas.io/ogdb")
    route = respx.get("https://test.api.opengwas.io/ogdb/api/user").respond(json={})
    login(token=make_jwt())
    assert route.called


def test_login_without_check_or_token(settings: Path) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("opengwaspy.signin._read_token", lambda: "  \n")
        with pytest.raises(LoginError, match="no token given"):
            login()
    login(token=make_jwt(), check=False)
    assert (settings / "config.toml").exists()


def test_login_warns_when_another_credential_wins(
    settings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENGWAS_URL", "http://dev:6433")
    monkeypatch.setenv("OPENGWAS_TOKEN", "dev-key")
    with pytest.warns(UserWarning, match="a developer key from environment takes precedence"):
        login(token=make_jwt(), check=False)
    save_dotenv("jwt", make_jwt(sub="other"), settings / ".env")
    monkeypatch.delenv("OPENGWAS_TOKEN")
    with pytest.warns(UserWarning, match="another token from .*\\.env takes precedence"):
        login(token=make_jwt(), check=False)


def test_login_warns_when_the_configuration_is_invalid(
    settings: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENGWAS_TOKEN", "dev-key")  # a developer key with no URL
    with pytest.warns(UserWarning, match="configuration is not valid"):
        login(token=make_jwt(), check=False)


def test_login_local_warns_when_git_does_not_ignore_dotenv(tmp_path: Path) -> None:
    if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
        pytest.skip("git is not installed")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.warns(UserWarning, match="git does not ignore it") as caught:
        login(local=True, token=make_jwt(), check=False, path=tmp_path / ".env")
    assert any("does not read from the current directory" in str(w.message) for w in caught)
    (tmp_path / ".gitignore").write_text(".env\n")
    with pytest.warns() as caught:
        login(local=True, token=make_jwt(), check=False, path=tmp_path / ".env")
    assert not [w for w in caught if "git does not ignore" in str(w.message)]


# logout and auth_status


def test_logout(settings: Path) -> None:
    assert logout() is False
    assert logout(local=True) is False
    save_setting("url", "http://keep:1", settings / "config.toml")
    save_setting("jwt", make_jwt(), settings / "config.toml")
    save_dotenv("jwt", make_jwt(), settings / ".env")
    assert logout(local=True) is True
    assert "OPENGWAS_JWT" not in (settings / ".env").read_text()
    assert logout() is True
    assert (settings / "config.toml").read_text() == 'url = "http://keep:1"\n'


@respx.mock
def test_auth_status(settings: Path) -> None:
    token = make_jwt()
    save_setting("jwt", token, settings / "config.toml")
    status = auth_status()
    assert status.kind == "OpenGWAS token"
    assert status.source == str(settings / "config.toml")
    assert status.expires is not None and status.user is None
    respx.get(GATEWAY_USER).respond(json={"user": "u-1", "tier": "UOB"})
    text = auth_status(check=True).describe()
    assert "Signed in:  u-1 (tier UOB)" in text and "Expires:" in text
    assert token not in text
    none = auth_status(config=Config(base_url="http://x:1"))
    assert none.kind == "none" and "Expires" not in none.describe()


# The opengwaspy command


@respx.mock
def test_cli_login_auth_logout(settings: Path, capsys: pytest.CaptureFixture[str]) -> None:
    token = make_jwt()
    respx.get(GATEWAY_USER).respond(json={"user": "u-1"})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("opengwaspy.signin._read_token", lambda: token)
        assert cli.main(["login", "--no-browser"]) == 0
    assert cli.main(["auth", "--check"]) == 0
    out = capsys.readouterr().out
    assert "Credential: OpenGWAS token" in out and "Signed in:  u-1" in out
    assert token not in out
    assert cli.main(["logout"]) == 0
    assert cli.main(["logout"]) == 1
    assert "No OpenGWAS token is saved" in capsys.readouterr().out


def test_cli_reports_errors(settings: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("opengwaspy.signin._read_token", lambda: "not-a-token")
        assert cli.main(["login", "--no-check"]) == 1
    assert "opengwaspy login: that is not an OpenGWAS token" in capsys.readouterr().err
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("OPENGWAS_TOKEN", "dev-key")
        assert cli.main(["auth"]) == 1
    assert "needs the Data API's URL" in capsys.readouterr().err


def test_cli_ctrl_c(settings: Path) -> None:
    def interrupted() -> str:
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("opengwaspy.signin._read_token", interrupted)
        assert cli.main(["login"]) == 1


def test_cli_local_logout(settings: Path, capsys: pytest.CaptureFixture[str]) -> None:
    save_dotenv("jwt", make_jwt(), settings / ".env")
    assert cli.main(["logout", "--local"]) == 0
    assert "from ./.env" in capsys.readouterr().out


def test_read_token_from_a_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    from opengwaspy.signin import _read_token

    monkeypatch.setattr("sys.stdin", io.StringIO("tok.en.x\nrest"))
    assert _read_token() == "tok.en.x\n"

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("getpass.getpass", lambda prompt: "hidden.to.ken")
    assert _read_token() == "hidden.to.ken"


def test_configured_url_falls_back_to_the_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    from opengwaspy.signin import _configured_url

    monkeypatch.setattr(
        "opengwaspy.signin.Config.load", lambda **kw: (_ for _ in ()).throw(ConfigError("x"))
    )
    assert _configured_url() == "https://api.opengwas.io/ogdb"
