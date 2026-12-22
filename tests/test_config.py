import os
from pathlib import Path

import pytest

from opengwaspy.auth import DeveloperKey, NoAuth, OpenGWASToken
from opengwaspy.config import PROFILES, Config, ConfigError, config_path


@pytest.fixture
def no_file(tmp_path: Path) -> Path:
    return tmp_path / "absent.toml"


def write(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def test_defaults(no_file: Path) -> None:
    cfg = Config.load(environ={}, config_file=no_file)
    assert cfg.base_url == PROFILES["gateway"] == "https://api.opengwas.io/ogdb"
    assert cfg.auth == NoAuth()
    assert cfg.auth_source is None
    assert cfg.max_in_flight == 4


def test_argument_beats_environment_beats_file(tmp_path: Path) -> None:
    file = write(tmp_path / "c.toml", 'url = "http://file:1"\ntoken = "filekey"\n')
    env = {"OPENGWAS_URL": "http://env:2", "OPENGWAS_TOKEN": "envkey"}
    assert Config.load(environ={}, config_file=file).base_url == "http://file:1"
    assert Config.load(environ={}, config_file=file).auth == DeveloperKey("filekey")
    assert Config.load(environ=env, config_file=file).base_url == "http://env:2"
    assert Config.load(environ=env, config_file=file).auth == DeveloperKey("envkey")
    cfg = Config.load("http://arg:3/", token="argkey", environ=env, config_file=file)
    assert cfg.base_url == "http://arg:3"
    assert cfg.auth == DeveloperKey("argkey")


def test_jwt_gives_opengwas_token(no_file: Path) -> None:
    cfg = Config.load(environ={"OPENGWAS_JWT": "ey.j.w"}, config_file=no_file)
    assert cfg.auth == OpenGWASToken("ey.j.w")


def test_explicit_provider_wins(no_file: Path) -> None:
    provider = OpenGWASToken("x")
    cfg = Config.load(auth=provider, environ={"OPENGWAS_TOKEN": "k"}, config_file=no_file)
    assert cfg.auth is provider


def test_both_credentials_at_one_level_is_an_error(no_file: Path) -> None:
    with pytest.raises(ConfigError, match="set only one"):
        Config.load(environ={"OPENGWAS_TOKEN": "k", "OPENGWAS_JWT": "j"}, config_file=no_file)


def test_higher_level_credential_overrides_other_kind(no_file: Path) -> None:
    cfg = Config.load(jwt="j", environ={"OPENGWAS_TOKEN": "k"}, config_file=no_file)
    assert cfg.auth == OpenGWASToken("j")


def test_profiles(no_file: Path) -> None:
    cfg = Config.load(profile="gateway", environ={}, config_file=no_file)
    assert cfg.base_url == "https://api.opengwas.io/ogdb"
    env = {"OPENGWAS_PROFILE": "gateway"}
    assert Config.load(environ=env, config_file=no_file).base_url == PROFILES["gateway"]
    # A URL at the same level beats the profile.
    env["OPENGWAS_URL"] = "http://x:1"
    assert Config.load(environ=env, config_file=no_file).base_url == "http://x:1"
    with pytest.raises(ConfigError, match="unknown profile"):
        Config.load(profile="nope", environ={}, config_file=no_file)


def test_options_pass_through(no_file: Path) -> None:
    cfg = Config.load(environ={}, config_file=no_file, timeout=5, max_in_flight=None)
    assert cfg.timeout == 5
    assert cfg.max_in_flight == 4
    assert cfg.with_options(max_attempts=2).max_attempts == 2


@pytest.mark.parametrize(
    "url", ["ftp://x", "localhost:6432", "http://", "http://x/?q=1", "http://x/#f"]
)
def test_bad_urls(url: str) -> None:
    with pytest.raises(ConfigError):
        Config(base_url=url)


@pytest.mark.parametrize(
    "field", [{"timeout": 0}, {"max_retry_wait": -1}, {"max_attempts": 0}, {"max_in_flight": 0}]
)
def test_bad_limits(field: dict[str, float]) -> None:
    with pytest.raises(ConfigError):
        Config(**field)  # type: ignore[arg-type]


def test_bad_toml(tmp_path: Path) -> None:
    file = write(tmp_path / "c.toml", "url = \n")
    with pytest.raises(ConfigError, match="cannot parse"):
        Config.load(environ={}, config_file=file)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_readable_credential_file_warns(tmp_path: Path) -> None:
    file = write(tmp_path / "c.toml", 'url = "http://x:1"\ntoken = "k"\n', mode=0o644)
    with pytest.warns(UserWarning, match="chmod 600"):
        Config.load(environ={}, config_file=file)


def test_config_path(tmp_path: Path) -> None:
    assert config_path({"OPENGWAS_CONFIG": str(tmp_path / "x.toml")}) == tmp_path / "x.toml"
    xdg = config_path({"XDG_CONFIG_HOME": str(tmp_path)})
    assert xdg == tmp_path / "opengwaspy" / "config.toml"
    assert config_path({}).name == "config.toml"
    assert config_path().name == "config.toml"


def test_load_reads_default_file_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "c.toml", 'url = "http://cfg:9"\n')
    monkeypatch.setenv("OPENGWAS_CONFIG", str(tmp_path / "c.toml"))
    for key in ("OPENGWAS_URL", "OPENGWAS_PROFILE", "OPENGWAS_TOKEN", "OPENGWAS_JWT"):
        monkeypatch.delenv(key, raising=False)
    assert Config.load().base_url == "http://cfg:9"


@pytest.mark.parametrize(
    ("base", "path", "expected"),
    [
        ("http://h:6433", "api/status", "http://h:6433/api/status"),
        ("http://h:6433", "/api/status", "http://h:6433/api/status"),
        ("https://g.io/ogdb", "api/jobs", "https://g.io/ogdb/api/jobs"),
        ("https://g.io/ogdb", "/api/jobs", "https://g.io/ogdb/api/jobs"),
        # Paths the API returns already carry the Gateway's prefix.
        ("https://g.io/ogdb", "/ogdb/api/jobs/1", "https://g.io/ogdb/api/jobs/1"),
        ("http://h:6433", "https://other/x", "https://other/x"),
    ],
)
def test_url_resolution(base: str, path: str, expected: str) -> None:
    assert Config(base_url=base).url(path) == expected


# The project's .env, the Gateway default and developer keys (#145)


def test_dotenv_sits_between_environment_and_config_file(tmp_path: Path) -> None:
    file = write(tmp_path / "c.toml", 'url = "http://file:1"\njwt = "file.j.w"\n')
    dotenv = write(
        tmp_path / ".env",
        "# comment\nexport OPENGWAS_URL='http://dotenv:2'\nOPENGWAS_JWT=\"dot.j.w\"\n"
        "OPENGWAS_TOKEN=\nUNRELATED=secret\nnot a line\n",
    )
    cfg = Config.load(environ={}, config_file=file, dotenv_file=dotenv)
    assert cfg.base_url == "http://dotenv:2"
    assert cfg.auth == OpenGWASToken("dot.j.w")
    assert cfg.auth_source == str(dotenv)
    env = {"OPENGWAS_URL": "http://env:3", "OPENGWAS_JWT": "env.j.w"}
    cfg = Config.load(environ=env, config_file=file, dotenv_file=dotenv)
    assert (cfg.base_url, cfg.auth, cfg.auth_source) == (
        "http://env:3",
        OpenGWASToken("env.j.w"),
        "environment",
    )
    cfg = Config.load(environ={}, config_file=file, dotenv_file=tmp_path / "absent")
    assert (cfg.auth, cfg.auth_source) == (OpenGWASToken("file.j.w"), str(file))
    cfg = Config.load(jwt="arg.j.w", environ=env, config_file=file, dotenv_file=dotenv)
    assert cfg.auth_source == "argument"


def test_dotenv_value_comments_and_quotes(tmp_path: Path) -> None:
    dotenv = write(tmp_path / ".env", "OPENGWAS_URL=http://x:1 # the dev API\n")
    assert Config.load(environ={}, config_file=tmp_path / "n", dotenv_file=dotenv).base_url == (
        "http://x:1"
    )


def test_both_credentials_in_dotenv_is_an_error(tmp_path: Path) -> None:
    dotenv = write(tmp_path / ".env", "OPENGWAS_TOKEN=k\nOPENGWAS_JWT=j.w.t\n")
    with pytest.raises(ConfigError, match=r"\.env\); set only one"):
        Config.load(environ={}, config_file=tmp_path / "n", dotenv_file=dotenv)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_readable_dotenv_with_a_credential_warns(tmp_path: Path) -> None:
    dotenv = write(tmp_path / ".env", "OPENGWAS_JWT=a.b.c\n", mode=0o644)
    with pytest.warns(UserWarning, match="chmod 600"):
        Config.load(environ={}, config_file=tmp_path / "n", dotenv_file=dotenv)


def test_developer_key_needs_a_url(no_file: Path) -> None:
    with pytest.raises(ConfigError, match=r"developer key \(environment\) is for the Data API"):
        Config.load(environ={"OPENGWAS_TOKEN": "k"}, config_file=no_file)
    with pytest.raises(ConfigError, match=r"developer key \(argument\)"):
        Config.load(auth=DeveloperKey("k"), environ={}, config_file=no_file)
    cfg = Config.load(
        environ={"OPENGWAS_TOKEN": "k", "OPENGWAS_URL": "http://h:6433"}, config_file=no_file
    )
    assert cfg.auth == DeveloperKey("k")
    # A profile is a URL too.
    assert Config.load(profile="local", token="k", environ={}, config_file=no_file).auth


def test_load_reads_the_default_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    write(tmp_path / ".env", "OPENGWAS_URL=http://cwd:7\n")
    monkeypatch.setattr("opengwaspy.config.dotenv_path", lambda: tmp_path / ".env")
    assert Config.load(environ={}, config_file=tmp_path / "n").base_url == "http://cwd:7"


def test_dotenv_path_is_in_the_current_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from opengwaspy import config

    monkeypatch.undo()  # the autouse fixture's stand-in
    monkeypatch.chdir(tmp_path)
    assert config.dotenv_path() == tmp_path / ".env"


def test_save_dotenv(tmp_path: Path) -> None:
    from opengwaspy.config import save_dotenv

    path = tmp_path / "sub" / ".env"
    save_dotenv("jwt", "a.b.c", path)
    save_dotenv("url", "http://x:1", path)
    assert path.read_text() == "OPENGWAS_JWT=a.b.c\nOPENGWAS_URL=http://x:1\n"
    save_dotenv("token", "dev", path)  # one credential only
    assert path.read_text() == "OPENGWAS_URL=http://x:1\nOPENGWAS_TOKEN=dev\n"
    save_dotenv("url", None, path)
    assert path.read_text() == "OPENGWAS_TOKEN=dev\n"
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(ConfigError, match="unknown setting"):
        save_dotenv("other", "x", path)
    with pytest.raises(ConfigError, match="quotes or spaces"):
        save_dotenv("url", 'a"b', path)


def test_remove_setting(tmp_path: Path) -> None:
    from opengwaspy.config import remove_setting, save_setting

    path = save_setting("jwt", "a.b.c", tmp_path / "c.toml")
    assert remove_setting("url", path) is False
    assert remove_setting("jwt", path) is True
    assert path.read_text() == ""
