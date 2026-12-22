"""Authentication providers.

A provider supplies the headers that authenticate a request. The Gateway takes
an OpenGWAS token (a JWT, from your OpenGWAS profile; see :func:`opengwaspy.login`),
and the Data API itself takes a developer key. Callers depend only on the
:class:`AuthProvider` protocol, so a later sign-in flow (for example an OAuth
device login with token refresh) becomes a new provider, with no change to
callers' code.
"""

from __future__ import annotations

import base64
import binascii
import json
import time
import warnings
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from opengwaspy.errors import AuthError

__all__ = [
    "PROFILE_URL",
    "TOKEN_ADVICE",
    "TOKEN_AUDIENCE",
    "AuthProvider",
    "DeveloperKey",
    "NoAuth",
    "OpenGWASToken",
]

#: Where a signed-in user makes an OpenGWAS token.
PROFILE_URL = "https://api.opengwas.io/profile/"

#: The audience (``aud``) of an OpenGWAS token, which the Gateway checks.
TOKEN_AUDIENCE = "api.opengwas.io"

#: A token this close to expiry (seconds) is warned about.
EXPIRY_WARNING = 2 * 86400

#: What to do about a token that is missing, expired or refused.
TOKEN_ADVICE = (
    f"Make a new token on your OpenGWAS profile ({PROFILE_URL}) and save it "
    "with `opengwaspy login` (or opengwaspy.login() in Python)."
)


@runtime_checkable
class AuthProvider(Protocol):
    """Supplies authentication headers, and may refresh its credential."""

    def headers(self) -> dict[str, str]:
        """Headers to add to every request."""
        ...

    def refresh(self) -> bool:
        """Try to renew the credential after a 401.

        Returns:
            True if the credential changed and the request is worth retrying.
        """
        ...


class _Bearer:
    """A fixed bearer token. Never shown in ``repr`` or ``str``."""

    kind = "token"

    def __init__(self, token: str) -> None:
        token = token.strip()
        if not token:
            raise ValueError(f"empty {self.kind}")
        if any(c.isspace() for c in token):
            raise ValueError(f"{self.kind} contains whitespace")
        self._token = token

    def headers(self) -> dict[str, str]:
        """The ``Authorization: Bearer`` header."""
        return {"Authorization": f"Bearer {self._token}"}

    def refresh(self) -> bool:
        """A fixed token cannot be renewed."""
        return False

    def __repr__(self) -> str:
        return f"{type(self).__name__}(<hidden>)"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is type(self) and isinstance(other, _Bearer) and other._token == self._token
        )

    def __hash__(self) -> int:
        return hash((type(self), self._token))


class DeveloperKey(_Bearer):
    """A Data API developer key, for calling the Data API directly.

    Developer keys are issued by the Data API's operators. Each acts as one
    developer, with its own share of the queue.
    """

    kind = "developer key"


def jwt_claims(token: str) -> dict[str, Any] | None:
    """The claims of a JWT, read without checking its signature.

    Only for showing when a token expires and refusing one that has, before any
    request. The signature is the Gateway's to check, and the Gateway also
    refuses a token that a newer one has replaced, whatever its claims say.

    Returns:
        The payload, or ``None`` if ``token`` is not a JWT with a JSON object payload.
    """
    parts = token.strip().split(".")
    if len(parts) != 3 or not all(parts):
        return None
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (binascii.Error, ValueError):
        return None
    return claims if isinstance(claims, dict) else None


class OpenGWASToken(_Bearer):
    """An OpenGWAS token (JWT), for calling OpenGWAS through the Gateway.

    Make one on your OpenGWAS profile (:data:`PROFILE_URL`), and save it with
    ``opengwaspy login``. A token lasts 14 days, and making a new one revokes
    the old one.

    A token whose ``exp`` has passed is refused before any request is sent
    (:class:`~opengwaspy.AuthError`, ``token_expired``), and one that expires
    within two days is warned about once.
    """

    kind = "OpenGWAS token"

    def __init__(self, token: str) -> None:
        super().__init__(token)
        self._claims = jwt_claims(self._token)
        self._warned = False

    @property
    def expires(self) -> datetime | None:
        """When the token expires (its ``exp``, in UTC), or ``None`` if it does not say."""
        exp = (self._claims or {}).get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            return None
        return datetime.fromtimestamp(exp, tz=timezone.utc)

    @property
    def audience(self) -> list[str]:
        """The token's audiences (``aud``)."""
        aud = (self._claims or {}).get("aud")
        if isinstance(aud, str):
            return [aud]
        return [a for a in aud if isinstance(a, str)] if isinstance(aud, list) else []

    @property
    def is_jwt(self) -> bool:
        """Whether the token is shaped as a JWT, with a readable payload."""
        return self._claims is not None

    def seconds_left(self, now: float | None = None) -> float | None:
        """Seconds until the token expires (negative once it has), or ``None``."""
        expires = self.expires
        if expires is None:
            return None
        return expires.timestamp() - (time.time() if now is None else now)

    def headers(self) -> dict[str, str]:
        """The ``Authorization: Bearer`` header.

        Raises:
            AuthError: The token has expired (``token_expired``); nothing is sent.
        """
        left = self.seconds_left()
        if left is not None and left <= 0:
            raise AuthError(
                401,
                "token_expired",
                f"your OpenGWAS token expired at {format_utc(self.expires)}. {TOKEN_ADVICE}",
            )
        if left is not None and left < EXPIRY_WARNING and not self._warned:
            self._warned = True
            warnings.warn(
                f"your OpenGWAS token expires at {format_utc(self.expires)}. {TOKEN_ADVICE}",
                stacklevel=2,
            )
        return super().headers()


def advice_for(provider: object) -> str:
    """What to tell someone whose credential the API refused (401), by its kind."""
    provider = getattr(provider, "current", provider)  # a wrapper such as the MCP server's
    if isinstance(provider, DeveloperKey):
        return (
            "Check the developer key (OPENGWAS_TOKEN) and that OPENGWAS_URL is the Data API "
            "it was issued for."
        )
    if isinstance(provider, NoAuth):
        return f"No credential is set. {TOKEN_ADVICE}"
    return TOKEN_ADVICE


def format_utc(when: datetime | None) -> str:
    """A time as opengwaspy shows one: UTC, to the minute."""
    return (
        when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if when else "an unknown time"
    )


class NoAuth:
    """No credential.

    The Data API answers its public routes (such as ``/api/status``); the
    Gateway answers none but its docs and spec.
    """

    def headers(self) -> dict[str, str]:
        """No headers."""
        return {}

    def refresh(self) -> bool:
        """Nothing to refresh."""
        return False

    def __repr__(self) -> str:
        return "NoAuth()"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, NoAuth)

    def __hash__(self) -> int:
        return hash(NoAuth)
