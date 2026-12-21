"""Run the synthetic HTTP benchmark with a disposable PostgreSQL container."""

import argparse
import re
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from os import environ
from pathlib import Path
from secrets import token_hex, token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from uuid import UUID

import psycopg
import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from psycopg import sql
from sqlalchemy import URL, create_engine

from examples.run_demo import ROOT
from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_semantic import (
    EMBEDDING_DIMENSIONS,
    SemanticRetriever,
    index_document,
)
from healthassist.main import create_app
from healthassist.m2_evaluation import FixtureOrderPlanner
from healthassist.query_limits import SHARED_KEY_ENV
from healthassist.seed_orders import seed_demo_orders

IMAGE = (
    "pgvector/pgvector@"
    "sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30"
)
DATABASE = "healthassist_load"
READER = "healthassist_load_reader"
WORKERS = 20


class SyntheticModels:
    model_id = "postgres-load-synthetic"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for _ in texts]

    def score(self, query: str, passages: list[str]) -> list[float]:
        return [0.9 for _ in passages]


def loopback_port(binding: str) -> int:
    match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})", binding.strip())
    if match is None or not 1 <= (port := int(match[1])) <= 65535:
        raise ValueError("Expected exactly one IPv4 loopback binding from Docker")
    return port


def connect_postgres(port: int, password: str) -> psycopg.Connection:
    for _ in range(40):
        try:
            return psycopg.connect(
                host="127.0.0.1",
                port=port,
                user="postgres",
                password=password,
                dbname=DATABASE,
                autocommit=True,
                connect_timeout=2,
            )
        except psycopg.OperationalError:
            sleep(0.4)
    raise RuntimeError("Temporary PostgreSQL did not start")


@contextmanager
def postgres() -> Iterator[tuple[URL, URL]]:
    password, reader_password = token_hex(24), token_hex(24)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--publish",
            "127.0.0.1::5432",
            "--env",
            "POSTGRES_PASSWORD",
            "--env",
            f"POSTGRES_DB={DATABASE}",
            IMAGE,
        ],
        env={**environ, "POSTGRES_PASSWORD": password},
        text=True,
        timeout=180,
    ).strip()
    if re.fullmatch(r"[a-f0-9]{64}", container) is None:
        raise RuntimeError("Docker did not identify the temporary container")
    try:
        port = loopback_port(
            subprocess.check_output(
                ["docker", "port", container, "5432/tcp"], text=True, timeout=10
            )
        )
        with connect_postgres(port, password) as connection:
            connection.execute("CREATE EXTENSION vector")
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(READER), sql.Literal(reader_password)
                )
            )
            versions = connection.execute(
                "SELECT current_setting('server_version'), extversion "
                "FROM pg_extension WHERE extname = 'vector'"
            ).fetchone()
            print(f"PostgreSQL / pgvector: {versions}", file=sys.stderr)
        owner = URL.create(
            "postgresql+psycopg",
            username="postgres",
            password=password,
            host="127.0.0.1",
            port=port,
            database=DATABASE,
        )
        yield owner, owner.set(username=READER, password=reader_password)
    finally:
        subprocess.run(
            ["docker", "rm", "--force", container],
            check=True,
            capture_output=True,
            timeout=20,
        )


def prepare_benchmark_database(owner: URL, now: datetime) -> None:
    engine = create_engine(owner)
    try:
        with engine.connect() as connection:
            config = Config(str(ROOT / "alembic.ini"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"GRANT SELECT ON products, orders, order_items TO {READER}"
            )
        seed_demo_orders(engine, now)
        manifest = (ROOT / "examples" / "knowledge-demo.json").read_bytes()
        document = import_draft(engine, KnowledgeDraft.model_validate_json(manifest))
        change_status(engine, document, PublicationStatus.REVIEWED, now)
        index_document(engine, document, SyntheticModels())
        change_status(engine, document, PublicationStatus.PUBLISHED, now)
    finally:
        engine.dispose()


def benchmark_app(
    owner: URL,
    reader: URL,
    tokens: dict[str, str],
    *,
    message_key: bytes,
    now: datetime,
    shared_quota_key: str | None,
) -> FastAPI:
    settings = {
        "HEALTHASSIST_PUBLIC_QUERIES_PER_MINUTE": "600",
        "HEALTHASSIST_USER_QUERIES_PER_MINUTE": "300",
    }
    if shared_quota_key is not None:
        settings[SHARED_KEY_ENV] = shared_quota_key
    models = SyntheticModels()
    return create_app(
        database_url=owner.render_as_string(hide_password=False),
        order_database_url=reader.render_as_string(hide_password=False),
        identity=DemoIdentity(
            {
                UUID(int=1): tokens["user_a"],
                UUID(int=2): tokens["user_b"],
            }
        ),
        message_key=message_key,
        order_clock=lambda: now,
        order_planner=FixtureOrderPlanner(),
        knowledge_semantic=SemanticRetriever(models, models),
        query_limit_settings=settings,
    )


@contextmanager
def serve_benchmark(app: FastAPI) -> Iterator[int]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_config=None, access_log=False, ws="none")
        )
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 15
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(0.03)
            if not server.started:
                raise RuntimeError("Temporary HTTP server did not start")
            yield port
        finally:
            server.should_exit = True
            worker.join(timeout=15)


def run_benchmark(
    app: FastAPI, token_file: Path, seconds: int, *, peer: FastAPI | None = None
) -> int:
    with ExitStack() as servers:
        port = servers.enter_context(serve_benchmark(app))
        command_line = [
            sys.executable,
            "-m",
            "examples.load_demo",
            "--port",
            str(port),
            "--tokens",
            str(token_file),
            "--workers",
            str(WORKERS),
            "--seconds",
            str(seconds),
            "--interval",
            "1",
        ]
        if peer is not None:
            peer_port = servers.enter_context(serve_benchmark(peer))
            command_line.extend(["--peer-port", str(peer_port)])
        started = monotonic()
        print(f"Running {WORKERS} workers for {seconds}s", file=sys.stderr, flush=True)
        with subprocess.Popen(command_line, cwd=ROOT) as load:
            try:
                while True:
                    remaining = started + seconds + 65 - monotonic()
                    if remaining <= 0:
                        raise RuntimeError(
                            "Load process exceeded its reporting deadline"
                        )
                    try:
                        return load.wait(timeout=min(60, remaining))
                    except subprocess.TimeoutExpired:
                        print(
                            f"Load elapsed: {monotonic() - started:.0f}s",
                            file=sys.stderr,
                            flush=True,
                        )
            finally:
                if load.poll() is None:
                    load.kill()
                    load.wait(timeout=10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument(
        "--shared-quota",
        action="store_true",
        help="run two API instances with one PostgreSQL query quota",
    )
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be a positive integer")

    with (
        postgres() as (owner, reader),
        TemporaryDirectory(prefix="healthassist-pg-load-") as work,
    ):
        tokens = {role: token_urlsafe(32) for role in ("user_a", "user_b")}
        token_file = Path(work) / "tokens.txt"
        token_file.write_text(
            "\n".join(f"{role}={value}" for role, value in tokens.items()) + "\n",
            encoding="utf-8",
        )
        now = datetime.now(UTC)
        prepare_benchmark_database(owner, now)
        message_key = Fernet.generate_key()
        shared_quota_key = token_hex(32) if args.shared_quota else None

        def build_app() -> FastAPI:
            return benchmark_app(
                owner,
                reader,
                tokens,
                message_key=message_key,
                now=now,
                shared_quota_key=shared_quota_key,
            )

        peer = build_app() if args.shared_quota else None
        if peer is not None:
            print(
                "Using two API instances with a shared PostgreSQL quota",
                file=sys.stderr,
            )
        status = run_benchmark(build_app(), token_file, args.seconds, peer=peer)
    raise SystemExit(status)


if __name__ == "__main__":
    main()
