from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist.identity import DemoIdentity
from healthassist.main import create_app

TOKEN_A = "synthetic-fixture-token-account-a"
TOKEN_B = "synthetic-fixture-token-account-b"


@pytest.fixture
def auth_a() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_A}"}


@pytest.fixture
def auth_b() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_B}"}


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    url = f"sqlite:///{(tmp_path / 'healthassist.sqlite3').as_posix()}"
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    finally:
        engine.dispose()
    return url


@pytest.fixture
def app_factory(database_url: str) -> Callable[[], FastAPI]:
    message_key = Fernet.generate_key()
    profile_key = Fernet.generate_key()

    def build_app() -> FastAPI:
        return create_app(
            database_url=database_url,
            identity=DemoIdentity({UUID(int=1): TOKEN_A, UUID(int=2): TOKEN_B}),
            order_database_url=database_url,
            message_key=message_key,
            profile_key=profile_key,
        )

    return build_app


@pytest.fixture
def client(app_factory: Callable[[], FastAPI]) -> Iterator[TestClient]:
    with TestClient(app_factory()) as test_client:
        yield test_client
