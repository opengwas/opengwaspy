"""Sign in to the OpenGWAS Gateway: get an OpenGWAS token and save it.

The Gateway (``https://api.opengwas.io/ogdb``) takes an OpenGWAS token, a JWT
you make on your OpenGWAS profile. :func:`login` opens that page, reads the
token you paste (without showing it), checks it, and saves it, so later
sessions sign in with it until it expires:

* **globally**, as ``jwt`` in your user config file (the default), or
* **locally**, as ``OPENGWAS_JWT`` in the current project's ``.env`` (``local=True``).

A token lasts 14 days, and making a new one revokes the old one: sign in again
when it expires. The same flow is on the command line as ``opengwaspy login``.

Developers calling the Data API itself use a developer key instead
(``OPENGWAS_URL`` and ``OPENGWAS_TOKEN``); see the authentication guide.
"""

from __future__ import annotations

import contextlib
import getpass
import subprocess
import sys
import warnings
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from opengwaspy.auth import (
    PROFILE_URL,
    TOKEN_ADVICE,
    TOKEN_AUDIENCE,
    DeveloperKey,
    OpenGWASToken,
    format_utc,
)
from opengwaspy.config import (
    PROFILES,
    Config,
    ConfigError,
    config_path,
    dotenv_path,
    remove_setting,
    save_dotenv,
    save_setting,
)
from opengwaspy.errors import AuthError, OpenGWASError

__all__ = ["AuthStatus", "LoginError", "auth_status", "login", "logout"]


class LoginError(OpenGWASError):
    """The token was not saved: it is not an OpenGWAS token, has expired, or was refused."""


@dataclass(frozen=True)
class AuthStatus:
    """How opengwaspy will sign in, as :func:`auth_status` finds it.

    Attributes:
        url: The API's base URL.
        kind: ``OpenGWAS token``, ``developer key``, or ``none``.
        source: Where the credential came from: ``argument``, ``environment``
            or a file's path; ``None`` if there is none.
        expires: When an OpenGWAS token expires, if it says.
        user: Who the API takes you to be, if checked (``/api/user``).
    """

    url: str
    kind: str
    source: str | None
    expires: datetime | None = None
    user: dict[str, Any] | None = None

    def describe(self) -> str:
        """A few lines for people."""
        lines = [f"API:        {self.url}", f"Credential: {self.kind}"]
        if self.source:
            lines.append(f"From:       {self.source}")
        if self.kind == OpenGWASToken.kind:
            lines.append(f"Expires:    {format_utc(self.expires)}")
        if self.user is not None:
            who = self.user.get("user") or self.user.get("uid") or "?"
            tier = self.user.get("tier")
            lines.append(f"Signed in:  {who}" + (f" (tier {tier})" if tier else ""))
        return "\n".join(lines)


def check_token(token: str) -> OpenGWASToken:
    """Check that a pasted token is an unexpired OpenGWAS token, without calling the API.

    Raises:
        LoginError: It is empty, not a JWT, not for OpenGWAS, or has expired.
    """
    try:
        provider = OpenGWASToken(token)
    except ValueError as exc:
        raise LoginError(f"that is not an OpenGWAS token: {exc}") from None
    if not provider.is_jwt:
        raise LoginError(
            "that is not an OpenGWAS token: a token has three parts separated by dots, "
            "and starts with 'ey'. Copy the whole token, with nothing around it."
        )
    if TOKEN_AUDIENCE not in provider.audience:
        raise LoginError(f"that token is not for OpenGWAS (its audience is not {TOKEN_AUDIENCE})")
    left = provider.seconds_left()
    if left is not None and left <= 0:
        raise LoginError(f"that token expired at {format_utc(provider.expires)}. {TOKEN_ADVICE}")
    return provider


def login(
    local: bool = False,
    *,
    token: str | None = None,
    url: str | None = None,
    browser: bool = True,
    check: bool = True,
    path: Path | None = None,
) -> Path:
    """Get an OpenGWAS token, check it, and save it for later sessions.

    With no ``token``, opens your OpenGWAS profile in a browser (sign in there,
    and make a token), then asks you to paste the token. Input is hidden.

    Args:
        local: Save to the current project's ``.env`` instead of your user
            config file. Keep that file out of version control.
        token: The token, instead of asking for it.
        url: The API to check the token against; defaults to the configured
            URL, else the Gateway.
        browser: Open the profile page in a browser.
        check: Ask the API who the token signs in (``/api/user``) before saving.
        path: The file to save to, instead of the default for ``local``.

    Returns:
        The file the token was saved to.

    Raises:
        LoginError: No token was given, it is not an unexpired OpenGWAS token,
            or the API refused it. Nothing is saved.
    """
    if token is None:
        token = _ask_for_token(browser)
    provider = check_token(token)
    target_url = url or _configured_url()

    if check:
        _check_with_api(provider, target_url)

    if local:
        saved = save_dotenv("jwt", provider._token, path or dotenv_path())
        _warn_if_not_ignored(saved)
    else:
        saved = save_setting("jwt", provider._token, path or config_path())

    print(f"Saved your OpenGWAS token to {saved}.")
    print(f"It expires at {format_utc(provider.expires)}; run `opengwaspy login` again then.")
    _warn_if_shadowed(saved, provider)
    _reconfigure_default_client(url)
    return saved


def logout(local: bool = False, *, path: Path | None = None) -> bool:
    """Remove a saved OpenGWAS token.

    Args:
        local: Remove it from the current project's ``.env`` instead of your
            user config file.
        path: The file, instead of the default for ``local``.

    Returns:
        True if a token was removed.
    """
    if local:
        target = path or dotenv_path()
        if not target.is_file() or "OPENGWAS_JWT" not in target.read_text(encoding="utf-8"):
            return False
        save_dotenv("jwt", None, target)
        return True
    return remove_setting("jwt", path or config_path())


def auth_status(*, check: bool = False, config: Config | None = None) -> AuthStatus:
    """How opengwaspy will sign in: the URL, the credential, where it came from, and its expiry.

    Args:
        check: Also ask the API who you are (``/api/user``).
        config: The configuration to describe; defaults to :meth:`Config.load`.
    """
    cfg = config or Config.load()
    kind = getattr(cfg.auth, "kind", "none")
    expires = cfg.auth.expires if isinstance(cfg.auth, OpenGWASToken) else None
    user = None
    if check:
        from opengwaspy.client import Client

        with Client(config=cfg) as client:
            user = client.user()
    return AuthStatus(cfg.base_url, kind, cfg.auth_source, expires, user)


# Internals


def _ask_for_token(browser: bool) -> str:
    print("Sign in to OpenGWAS and make a token on your profile page:")
    print(f"  {PROFILE_URL}")
    if browser:
        with contextlib.suppress(Exception):  # no browser is fine: the address is printed
            webbrowser.open(PROFILE_URL)
    token = _read_token()
    if not token.strip():
        raise LoginError("no token given; nothing saved")
    return token.strip()


def _read_token() -> str:
    """A pasted token, hidden; or one line of piped input."""
    if sys.stdin is not None and not sys.stdin.isatty():
        return sys.stdin.readline()
    return getpass.getpass("Paste your token (it is not shown), then press Enter: ")


def _configured_url() -> str:
    try:
        return Config.load(jwt="x.y.z").base_url
    except ConfigError:
        return PROFILES["gateway"]


def _check_with_api(provider: OpenGWASToken, url: str) -> None:
    from opengwaspy.client import Client
    from opengwaspy.errors import TransportError

    try:
        with Client(config=Config(base_url=url, auth=provider, max_attempts=2)) as client:
            client.user()
    except AuthError as exc:
        raise LoginError(f"{url} refused that token: {exc.message} {TOKEN_ADVICE}") from None
    except TransportError as exc:
        warnings.warn(
            f"could not reach {url} to check the token ({exc}); saving it anyway", stacklevel=3
        )


def _warn_if_not_ignored(path: Path) -> None:
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", path.name],
            cwd=path.parent,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if result.returncode == 1:  # in a repository, and not ignored
        warnings.warn(
            f"{path} holds your OpenGWAS token but git does not ignore it;"
            " add '.env' to .gitignore",
            stacklevel=3,
        )


def _warn_if_shadowed(saved: Path, provider: OpenGWASToken) -> None:
    try:
        active = Config.load()
    except ConfigError as exc:
        warnings.warn(
            f"the token was saved, but the configuration is not valid: {exc}", stacklevel=3
        )
        return
    if active.auth == provider:
        return
    if active.auth_source is None:
        warnings.warn(
            f"the token was saved to {saved}, which opengwaspy does not read from the"
            f" current directory ({Path.cwd()})",
            stacklevel=3,
        )
        return
    what = "a developer key" if isinstance(active.auth, DeveloperKey) else "another token"
    warnings.warn(
        f"the token was saved to {saved}, but {what} from {active.auth_source} takes "
        "precedence; remove it there to use the saved token",
        stacklevel=3,
    )


def _reconfigure_default_client(url: str | None) -> None:
    from opengwaspy.client import configure

    with contextlib.suppress(ConfigError):  # reported by _warn_if_shadowed
        configure(url)
