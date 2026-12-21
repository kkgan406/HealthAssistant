import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from healthassist import platform_identity
from healthassist.identity import IdentityUnavailable
from healthassist.platform_identity import AUDIENCE_ENV, JWKS_ENV, configured_identity


def test_invalid_platform_configuration_does_not_fall_back_to_demo(
    platform_settings: dict[str, str],
) -> None:
    incomplete = {JWKS_ENV: "https://issuer.example.test/keys"}
    with pytest.raises(ValueError, match="平台身份配置"):
        configured_identity(incomplete)
    with pytest.raises(ValueError, match="HTTPS"):
        configured_identity(
            {**platform_settings, JWKS_ENV: "http://issuer.example.test/keys"}
        )


def test_platform_checks_signature_claims_and_rejects_demo_credentials(
    monkeypatch: pytest.MonkeyPatch,
    platform_settings: dict[str, str],
    platform_jwks: list[dict[str, str]],
    issue_platform_token: Callable[..., str],
) -> None:
    monkeypatch.setattr(
        platform_identity, "read_jwks", lambda _: {"keys": platform_jwks}
    )
    identity = configured_identity(
        {**platform_settings, "HEALTHASSIST_DEMO_TOKEN_A": "synthetic-demo-only"}
    )
    good = issue_platform_token()
    user_id = identity.authenticate(good)
    assert user_id is not None
    assert identity.authenticate(good) == user_id
    assert (
        identity.authenticate(issue_platform_token(subject="synthetic-owner-b"))
        != user_id
    )
    assert identity.authenticate("synthetic-demo-only") is None
    assert identity.authenticate(issue_platform_token(token_type="JWT")) is None
    assert identity.authenticate(issue_platform_token(subject="")) is None
    assert (
        identity.authenticate(issue_platform_token(claims={"aud": "different-api"}))
        is None
    )
    assert (
        identity.authenticate(
            issue_platform_token(claims={"iss": "https://other.example.test"})
        )
        is None
    )
    past = datetime.now(UTC) - timedelta(minutes=1)
    future = datetime.now(UTC) + timedelta(minutes=1)
    assert identity.authenticate(issue_platform_token(claims={"exp": past})) is None
    assert identity.authenticate(issue_platform_token(claims={"nbf": future})) is None
    different_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert identity.authenticate(issue_platform_token(key=different_key)) is None

    other_audience = configured_identity(
        {**platform_settings, AUDIENCE_ENV: "second-api"}
    )
    assert other_audience.authenticate(good) is None


def test_jwks_refresh_is_bounded_and_supports_rotation(
    monkeypatch: pytest.MonkeyPatch,
    platform_settings: dict[str, str],
    platform_jwks: list[dict[str, str]],
    issue_platform_token: Callable[..., str],
) -> None:
    clock = [100.0]
    requests: list[str] = []

    def fetch(url: str) -> dict[str, object]:
        requests.append(url)
        return {"keys": platform_jwks}

    monkeypatch.setattr(platform_identity, "monotonic", lambda: clock[0], raising=False)
    monkeypatch.setattr(platform_identity, "read_jwks", fetch)
    identity = configured_identity(platform_settings)
    previous = issue_platform_token()
    owner = identity.authenticate(previous)
    assert owner is not None
    for unknown_kid in ("unknown-1", "unknown-2"):
        assert identity.authenticate(issue_platform_token(kid=unknown_kid)) is None
    assert requests == [platform_settings[JWKS_ENV]]

    replacement = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    platform_jwks[:] = [
        {
            **json.loads(RSAAlgorithm.to_jwk(replacement.public_key())),
            "kid": "platform-key-2",
        }
    ]
    clock[0] += 10
    assert (
        identity.authenticate(
            issue_platform_token(kid="platform-key-2", key=replacement)
        )
        == owner
    )
    assert len(requests) == 2
    assert identity.authenticate(previous) is None


def test_expired_jwks_is_not_reused_if_refresh_fails(
    monkeypatch: pytest.MonkeyPatch,
    platform_settings: dict[str, str],
    platform_jwks: list[dict[str, str]],
    issue_platform_token: Callable[..., str],
) -> None:
    clock = [100.0]
    requests: list[str] = []

    def fetch(url: str) -> dict[str, object]:
        requests.append(url)
        if len(requests) > 1:
            raise httpx.ConnectError("synthetic-provider-outage")
        return {"keys": platform_jwks}

    monkeypatch.setattr(platform_identity, "monotonic", lambda: clock[0])
    monkeypatch.setattr(platform_identity, "read_jwks", fetch)
    token = issue_platform_token()
    identity = configured_identity(platform_settings)
    user = identity.authenticate(token)
    assert user is not None
    clock[0] += 10
    with pytest.raises(IdentityUnavailable):
        identity.authenticate(issue_platform_token(kid="unknown-key"))
    assert identity.authenticate(token) == user
    clock[0] += 300
    for _ in range(2):
        with pytest.raises(IdentityUnavailable):
            identity.authenticate(token)
    assert len(requests) == 3


def test_jwks_fetch_does_not_follow_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    urls: list[str] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(
            302, headers={"Location": "https://other.example.test/keys"}
        )

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        monkeypatch.setattr(platform_identity.httpx, "stream", client.stream)
        with pytest.raises(httpx.HTTPStatusError):
            platform_identity.read_jwks("https://issuer.example.test/keys")
    assert urls == ["https://issuer.example.test/keys"]
