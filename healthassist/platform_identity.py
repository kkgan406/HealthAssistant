import json
from collections.abc import Mapping
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from healthassist.identity import DemoIdentity, IdentityProvider, IdentityUnavailable

ISSUER_ENV = "HEALTHASSIST_PLATFORM_ISSUER"
AUDIENCE_ENV = "HEALTHASSIST_PLATFORM_AUDIENCE"
JWKS_ENV = "HEALTHASSIST_PLATFORM_JWKS_URL"
MAX_TOKEN_LENGTH = 16_384
MAX_KEY_ID_LENGTH = 256
MAX_JWKS_BYTES = 262_144
JWKS_TIMEOUT_SECONDS = 2.0
JWKS_TTL_SECONDS = 300
JWKS_REFRESH_INTERVAL_SECONDS = 5


def require_https(value: str, setting: str) -> None:
    try:
        url = urlsplit(value)
        port = url.port
        valid = (
            url.scheme == "https"
            and bool(url.hostname)
            and (port is None or port > 0)
            and url.username is None
            and url.password is None
            and not url.fragment
            and not any(char.isspace() for char in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{setting} 必须是有效的 HTTPS 地址")


def read_jwks(url: str) -> dict[str, object]:
    require_https(url, JWKS_ENV)
    document = bytearray()
    deadline = monotonic() + JWKS_TIMEOUT_SECONDS
    with httpx.stream(
        "GET",
        url,
        follow_redirects=False,
        timeout=JWKS_TIMEOUT_SECONDS,
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            if monotonic() > deadline or len(document) + len(chunk) > MAX_JWKS_BYTES:
                raise ValueError("JWKS response exceeds fetch limits")
            document.extend(chunk)
    result = json.loads(document)
    if not isinstance(result, dict):
        raise ValueError("JWKS response must be an object")
    return result


def signing_keys(document: dict[str, object]) -> dict[str, RSAPublicKey]:
    entries = document.get("keys")
    if not isinstance(entries, list):
        raise ValueError("JWKS response has no key list")
    keys: dict[str, RSAPublicKey] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key_id = entry.get("kid")
        operations = entry.get("key_ops")
        if (
            not isinstance(key_id, str)
            or not 0 < len(key_id) <= MAX_KEY_ID_LENGTH
            or entry.get("kty") != "RSA"
            or entry.get("use") not in (None, "sig")
            or entry.get("alg") not in (None, "RS256")
            or (
                operations is not None
                and (not isinstance(operations, list) or "verify" not in operations)
            )
        ):
            continue
        try:
            key = jwt.PyJWK.from_dict(entry, algorithm="RS256").key
        except (jwt.PyJWTError, ValueError, TypeError):
            continue
        if isinstance(key, RSAPublicKey) and key.key_size >= 2048:
            if key_id in keys:
                raise ValueError("JWKS contains duplicate signing key IDs")
            keys[key_id] = key
    if not keys:
        raise ValueError("JWKS contains no usable signing key")
    return keys


class SigningKeyCache:
    def __init__(self, url: str) -> None:
        self._url = url
        self._lock = Lock()
        self._keys: dict[str, RSAPublicKey] = {}
        self._expires_at = 0.0
        self._retry_at = 0.0
        self._unavailable = False

    def get(self, key_id: str) -> RSAPublicKey | None:
        with self._lock:
            now = monotonic()
            cached = self._keys.get(key_id)
            if cached is not None and now < self._expires_at:
                return cached
            if now >= self._retry_at:
                try:
                    self._keys = signing_keys(read_jwks(self._url))
                except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                    self._unavailable = True
                else:
                    self._expires_at = monotonic() + JWKS_TTL_SECONDS
                    self._unavailable = False
                finally:
                    self._retry_at = monotonic() + JWKS_REFRESH_INTERVAL_SECONDS
            if self._unavailable:
                raise IdentityUnavailable
            return self._keys.get(key_id) if monotonic() < self._expires_at else None


class PlatformIdentity:
    def __init__(self, issuer: str, audience: str, jwks_url: str) -> None:
        require_https(issuer, ISSUER_ENV)
        require_https(jwks_url, JWKS_ENV)
        if urlsplit(issuer).query or not audience.strip():
            raise ValueError("平台身份配置的签发方或受众无效")
        self._issuer = issuer
        self._audience = audience
        self._keys = SigningKeyCache(jwks_url)

    def authenticate(self, token: str) -> UUID | None:
        if len(token) > MAX_TOKEN_LENGTH or not token.isascii():
            return None
        try:
            header = jwt.get_unverified_header(token)
            key_id = header.get("kid")
            if (
                header.get("alg") != "RS256"
                or header.get("typ") not in ("at+jwt", "application/at+jwt")
                or "crit" in header
                or not isinstance(key_id, str)
                or not 0 < len(key_id) <= MAX_KEY_ID_LENGTH
            ):
                return None
            key = self._keys.get(key_id)
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["RS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={"require": ["iss", "aud", "sub", "exp"]},
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return None
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            return None
        return uuid5(NAMESPACE_URL, json.dumps(["healthassist", self._issuer, subject]))


def configured_identity(settings: Mapping[str, str]) -> IdentityProvider:
    names = (ISSUER_ENV, AUDIENCE_ENV, JWKS_ENV)
    if not any(name in settings for name in names):
        return DemoIdentity.from_environment(settings)
    issuer, audience, jwks_url = (settings.get(name, "") for name in names)
    if not all((issuer, audience, jwks_url)):
        raise ValueError("平台身份配置需要同时提供签发方、受众和 JWKS 地址")
    return PlatformIdentity(issuer, audience, jwks_url)
