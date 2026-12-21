import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm


@pytest.fixture
def platform_settings() -> dict[str, str]:
    return {
        "HEALTHASSIST_PLATFORM_ISSUER": "https://issuer.example.test",
        "HEALTHASSIST_PLATFORM_AUDIENCE": "healthassist-api",
        "HEALTHASSIST_PLATFORM_JWKS_URL": "https://issuer.example.test/keys",
    }


@pytest.fixture
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def platform_jwks(signing_key: rsa.RSAPrivateKey) -> list[dict[str, str]]:
    key = json.loads(RSAAlgorithm.to_jwk(signing_key.public_key()))
    return [{**key, "kid": "platform-key-1", "use": "sig", "alg": "RS256"}]


@pytest.fixture
def issue_platform_token(
    signing_key: rsa.RSAPrivateKey, platform_settings: dict[str, str]
) -> Callable[..., str]:
    def issue(
        *,
        subject: str = "synthetic-owner-a",
        claims: dict[str, object] | None = None,
        key: rsa.RSAPrivateKey = signing_key,
        kid: str = "platform-key-1",
        token_type: str = "at+jwt",
    ) -> str:
        claims = {
            "iss": platform_settings["HEALTHASSIST_PLATFORM_ISSUER"],
            "aud": platform_settings["HEALTHASSIST_PLATFORM_AUDIENCE"],
            "sub": subject,
            "exp": datetime.now(UTC) + timedelta(minutes=10),
            **(claims or {}),
        }
        return jwt.encode(
            claims, key, algorithm="RS256", headers={"kid": kid, "typ": token_type}
        )

    return issue
