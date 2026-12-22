import pytest

from opengwaspy.auth import AuthProvider, DeveloperKey, NoAuth, OpenGWASToken


@pytest.mark.parametrize("cls", [DeveloperKey, OpenGWASToken])
def test_bearer_headers_and_hidden_token(cls: type[DeveloperKey]) -> None:
    provider = cls("  s3cret-token ")
    assert provider.headers() == {"Authorization": "Bearer s3cret-token"}
    assert provider.refresh() is False
    assert "s3cret" not in repr(provider)
    assert "s3cret" not in str(provider)
    assert isinstance(provider, AuthProvider)


@pytest.mark.parametrize("bad", ["", "   ", "two words", "tab\there"])
def test_bearer_rejects_bad_tokens(bad: str) -> None:
    with pytest.raises(ValueError):
        DeveloperKey(bad)


def test_equality_depends_on_kind_and_token() -> None:
    assert DeveloperKey("a") == DeveloperKey("a")
    assert DeveloperKey("a") != DeveloperKey("b")
    assert DeveloperKey("a") != OpenGWASToken("a")
    assert len({DeveloperKey("a"), DeveloperKey("a"), OpenGWASToken("a")}) == 2


def test_no_auth() -> None:
    assert NoAuth().headers() == {}
    assert NoAuth().refresh() is False
    assert NoAuth() == NoAuth()
    assert hash(NoAuth()) == hash(NoAuth())
    assert repr(NoAuth()) == "NoAuth()"
    assert isinstance(NoAuth(), AuthProvider)


# OpenGWAS tokens: expiry (#145)


def test_token_reads_its_claims() -> None:
    from tests.fakes import make_jwt

    token = OpenGWASToken(make_jwt(expires_in=3600, aud=["a", "api.opengwas.io"]))
    assert token.is_jwt
    assert token.audience == ["a", "api.opengwas.io"]
    assert token.expires is not None
    left = token.seconds_left()
    assert left is not None and 3500 < left <= 3600
    plain = OpenGWASToken("not-a-jwt")
    assert not plain.is_jwt and plain.expires is None and plain.audience == []
    assert plain.seconds_left() is None
    assert OpenGWASToken(make_jwt(exp="soon")).expires is None
    assert OpenGWASToken(make_jwt(exp=True)).expires is None
    assert OpenGWASToken(make_jwt(aud=5)).audience == []


def test_jwt_claims_refuses_non_objects() -> None:
    import base64

    from opengwaspy.auth import jwt_claims

    array = base64.urlsafe_b64encode(b"[1]").decode().rstrip("=")
    assert jwt_claims(f"a.{array}.c") is None
    assert jwt_claims("a.b") is None
    assert jwt_claims("a..c") is None


def test_expired_token_is_refused_before_sending() -> None:
    from opengwaspy.errors import AuthError
    from tests.fakes import make_jwt

    token = OpenGWASToken(make_jwt(expires_in=-10))
    with pytest.raises(AuthError, match=r"expired at .*opengwaspy login") as caught:
        token.headers()
    assert caught.value.error == "token_expired"


def test_token_near_expiry_warns_once() -> None:
    import warnings

    from tests.fakes import make_jwt

    token = OpenGWASToken(make_jwt(expires_in=3600))
    with pytest.warns(UserWarning, match=r"expires at .*opengwaspy login"):
        token.headers()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        token.headers()
        OpenGWASToken(make_jwt()).headers()  # 14 days left: nothing said


def test_advice_by_kind() -> None:
    from opengwaspy.auth import TOKEN_ADVICE, advice_for

    assert advice_for(OpenGWASToken("a.b.c")) == TOKEN_ADVICE
    assert "OPENGWAS_URL" in advice_for(DeveloperKey("k"))
    assert advice_for(NoAuth()).startswith("No credential is set.")

    class Wrapper:
        current = DeveloperKey("k")

    assert "OPENGWAS_TOKEN" in advice_for(Wrapper())
