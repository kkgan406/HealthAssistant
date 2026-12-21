from collections.abc import Mapping
from hashlib import sha256
from hmac import compare_digest
from os import environ
from typing import Protocol
from uuid import UUID

DEMO_TOKEN_ENV = {
    UUID(int=1): "HEALTHASSIST_DEMO_TOKEN_A",
    UUID(int=2): "HEALTHASSIST_DEMO_TOKEN_B",
}


class IdentityUnavailable(Exception):
    pass


class IdentityProvider(Protocol):
    def authenticate(self, token: str) -> UUID | None: ...


class DemoIdentity:
    def __init__(self, credentials: Mapping[UUID, str]) -> None:
        if any(
            not token or any(char.isspace() for char in token)
            for token in credentials.values()
        ):
            raise ValueError(
                "Demo credentials must be non-empty and contain no whitespace"
            )
        if len(set(credentials.values())) != len(credentials):
            raise ValueError("Demo credentials must be distinct")
        self._digests = {
            user_id: sha256(token.encode()).digest()
            for user_id, token in credentials.items()
        }

    @classmethod
    def from_environment(cls, settings: Mapping[str, str] = environ) -> "DemoIdentity":
        return cls(
            {
                user_id: settings[name]
                for user_id, name in DEMO_TOKEN_ENV.items()
                if name in settings
            }
        )

    def authenticate(self, token: str) -> UUID | None:
        digest = sha256(token.encode()).digest()
        for user_id, expected in self._digests.items():
            if compare_digest(digest, expected):
                return user_id
        return None
