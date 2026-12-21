from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from os import environ
from subprocess import run
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.errors import InsufficientPrivilege, ReadOnlySqlTransaction
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import CreateSchema, DropSchema

from examples.load_postgres import serve_benchmark
from healthassist.identity import DemoIdentity
from healthassist.knowledge_semantic import (
    EMBEDDING_DIMENSIONS,
    SemanticRetriever,
    index_document,
)
from healthassist.main import create_app
from healthassist.m2_evaluation import FixtureOrderPlanner
from healthassist.orders import create_order_engine
from healthassist.seed_orders import seed_demo_orders

CONSENT = "/api/v1/consents/order_personalization"
PROFILE_CONSENT = "/api/v1/consents/long_term_profile"
PROFILE = "/api/v1/profile"
ORDERS = "/api/v1/orders"
ADMIN_KNOWLEDGE = "/api/v1/admin/knowledge"
AS_OF = datetime(2026, 3, 1, 16, 0, tzinfo=UTC)


def pg_tool(
    url: URL, program: str, arguments: list[str], archive: bytes | None = None
) -> bytes:
    container = environ.get("HEALTHASSIST_TEST_POSTGRES_CLIENT_CONTAINER")
    settings = {
        "PGHOST": "127.0.0.1" if container else (url.host or "127.0.0.1"),
        "PGPORT": "5432" if container else str(url.port or 5432),
        "PGUSER": url.username or "",
        "PGDATABASE": url.database or "",
        "PGPASSWORD": url.password or "",
    }
    prefix = ["docker", "exec", "-i"] if container else []
    if container:
        for name in settings:
            prefix.extend(["--env", name])
        prefix.append(container)
    result = run(
        [
            *prefix,
            program,
            "--no-password",
            "--dbname",
            settings["PGDATABASE"],
            *arguments,
        ],
        input=archive,
        capture_output=True,
        env={**environ, **settings},
        timeout=45,
    )
    if result.returncode:
        pytest.fail(
            f"{program} failed during the recovery test (exit {result.returncode})"
        )
    return result.stdout


@pytest.fixture
def postgres_restore_url() -> URL:
    value = environ.get("HEALTHASSIST_TEST_POSTGRES_RESTORE_URL")
    if not value:
        pytest.skip("Requires a separate PostgreSQL restore test database")
    url = make_url(value)
    assert url.drivername == "postgresql+psycopg" and url.database
    return url


@pytest.fixture
def postgres_urls() -> Iterator[tuple[URL, URL]]:
    owner_dsn = environ.get("HEALTHASSIST_TEST_POSTGRES_URL")
    reader_dsn = environ.get("HEALTHASSIST_TEST_POSTGRES_READER_URL")
    if owner_dsn is None and reader_dsn is None:
        pytest.skip("Requires an isolated pgvector test database and reader role")
    if not owner_dsn or not reader_dsn:
        pytest.fail("Both PostgreSQL test connection variables are required")
    owner_url, reader_url = make_url(owner_dsn), make_url(reader_dsn)
    assert owner_url.drivername == reader_url.drivername == "postgresql+psycopg"
    assert (owner_url.host, owner_url.port, owner_url.database) == (
        reader_url.host,
        reader_url.port,
        reader_url.database,
    ), "Owner and reader must connect to the same test database"

    owner = create_engine(owner_url)
    reader = create_engine(reader_url)
    schema = f"healthassist_qa_{uuid4().hex}"
    created = False
    try:
        with reader.connect() as connection:
            reader_role = connection.exec_driver_sql("SELECT current_user").scalar_one()
        with owner.begin() as connection:
            assert (
                connection.exec_driver_sql("SELECT current_user").scalar_one()
                != reader_role
            )
            assert connection.exec_driver_sql(
                "SELECT to_regclass('public.alembic_version') IS NULL"
            ).scalar_one(), "Use a dedicated PostgreSQL test database"
            assert connection.exec_driver_sql(
                "SELECT EXISTS (SELECT 1 FROM pg_extension e JOIN pg_namespace n "
                "ON e.extnamespace = n.oid WHERE e.extname = 'vector' AND n.nspname = 'public')"
            ).scalar_one(), "pgvector must be installed in the public schema"
            connection.execute(CreateSchema(schema))
            quoted_role = owner.dialect.identifier_preparer.quote(reader_role)
            connection.exec_driver_sql(
                f"GRANT USAGE ON SCHEMA {schema} TO {quoted_role}"
            )
        created = True
        options = f"-csearch_path={schema},public"
        yield (
            owner_url.update_query_dict({"options": options}),
            reader_url.update_query_dict({"options": options}),
        )
    finally:
        try:
            if created:
                with owner.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            reader.dispose()
            owner.dispose()


def migrate(engine: Engine, revision: str) -> None:
    with engine.connect() as connection:
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def test_postgres_shared_quota_across_instances_and_urgent_bypass(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    url, _ = postgres_urls
    engine = create_engine(url)
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    limits = {
        "HEALTHASSIST_QUERY_LIMIT_SHARED_KEY": "11" * 32,
        "HEALTHASSIST_PUBLIC_QUERIES_PER_MINUTE": "3",
        "HEALTHASSIST_USER_QUERIES_PER_MINUTE": "3",
    }

    def build():
        return create_app(
            database_url=url.render_as_string(hide_password=False),
            identity=identity,
            query_limit_settings=limits,
        )

    path = "/api/v1/navigation"
    try:
        migrate(engine, "head")
        with (
            TestClient(build()) as a,
            TestClient(build()) as b,
        ):
            # Keep the parallel admission test away from the next minute boundary.
            with engine.begin() as connection:
                connection.execute(
                    text("INSERT INTO query_quotas VALUES (0, :key, 1)"),
                    {"key": b"synthetic-expired-quota"},
                )
                left = connection.exec_driver_sql(
                    "SELECT 60 - mod(extract(epoch FROM clock_timestamp()), 60)"
                ).scalar_one()
                if left < 3:
                    connection.exec_driver_sql("SELECT pg_sleep(3)")
            start = Barrier(8, timeout=5)

            def public(index: int) -> int:
                start.wait()
                return (
                    (a, b)[index % 2]
                    .post(path, json={"message": "合成普通请求"})
                    .status_code
                )

            with ThreadPoolExecutor(max_workers=8) as workers:
                assert sorted(workers.map(public, range(8))) == [200] * 3 + [429] * 5
            limited = b.post(path, json={"message": "合成普通请求"})
            assert 1 <= int(limited.headers["Retry-After"]) <= 60
            for client in (a, b, a):
                assert client.get(ORDERS, headers=auth_a).status_code == 403
            assert b.get(ORDERS, headers=auth_a).status_code == 429
            assert b.get(ORDERS, headers=auth_b).status_code == 403
            assert (
                b.post(path, json={"message": "胸痛、呼吸困难"}).json()["status"]
                == "urgent_navigation"
            )
            with engine.begin() as connection:
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM query_quotas WHERE bucket = 0"
                    ).scalar_one()
                    == 0
                )
                connection.exec_driver_sql(
                    "ALTER TABLE query_quotas RENAME TO unavailable_query_quotas"
                )
            assert a.post(path, json={"message": "合成普通请求"}).status_code == 503
            assert (
                a.post(path, json={"message": "胸痛、呼吸困难"}).json()["status"]
                == "urgent_navigation"
            )
    finally:
        engine.dispose()


def test_postgres_empty_upgrade_and_readonly_orders(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01, FR-05 / T13, T14, T27, T28."""
    owner_url, reader_url = postgres_urls
    owner = create_engine(owner_url)
    reader = create_engine(reader_url)
    read_only_orders = create_order_engine(
        reader_url.render_as_string(hide_password=False)
    )
    try:
        migrate(owner, "head")
        seed_demo_orders(owner, AS_OF)
        with reader.connect() as connection:
            role = connection.exec_driver_sql("SELECT current_user").scalar_one()
        with owner.begin() as connection:
            assert (
                connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                == "0013"
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT vector_dims(array_fill(1::real, ARRAY[384])::vector)"
                ).scalar_one()
                == 384
            )
            quoted_role = owner.dialect.identifier_preparer.quote(role)
            connection.exec_driver_sql(
                f"GRANT SELECT ON products, orders, order_items TO {quoted_role}"
            )

        with read_only_orders.connect() as connection:
            assert (
                connection.exec_driver_sql("SHOW transaction_read_only").scalar_one()
                == "on"
            )
            assert (
                connection.exec_driver_sql("SHOW statement_timeout").scalar_one()
                == "1500ms"
            )
            with pytest.raises(DBAPIError) as rejected:
                connection.exec_driver_sql(
                    "UPDATE orders SET status = status WHERE FALSE"
                )
            assert isinstance(rejected.value.orig, ReadOnlySqlTransaction)
        with reader.connect() as connection:
            with pytest.raises(DBAPIError) as rejected:
                connection.exec_driver_sql(
                    "UPDATE orders SET status = status WHERE FALSE"
                )
            assert isinstance(rejected.value.orig, InsufficientPrivilege)

        identity = DemoIdentity(
            {
                UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
                UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
            }
        )
        with TestClient(
            create_app(
                database_url=owner_url.render_as_string(hide_password=False),
                order_database_url=reader_url.render_as_string(hide_password=False),
                identity=identity,
                order_clock=lambda: AS_OF,
            )
        ) as client:
            for headers, item in ((auth_a, "合成商品 A"), (auth_b, "合成商品 B")):
                assert client.get(ORDERS, headers=headers).status_code == 403
                client.put(
                    CONSENT,
                    headers=headers,
                    json={"granted": True, "expected_version": 0},
                ).raise_for_status()
                result = client.get(ORDERS, headers=headers).raise_for_status().json()
                assert [row["product_name"] for row in result["items"]] == [item]
            local_day = {
                "period": "custom",
                "date_from": "2026-03-01",
                "date_to": "2026-03-01",
                "timezone": "Asia/Shanghai",
            }
            matching = (
                client.get(ORDERS, headers=auth_a, params=local_day)
                .raise_for_status()
                .json()
            )
            assert [row["product_name"] for row in matching["items"]] == ["合成商品 A"]
            assert (
                client.get(ORDERS, headers=auth_b, params=local_day)
                .raise_for_status()
                .json()["items"]
                == []
            )
            client.put(
                CONSENT, headers=auth_a, json={"granted": False, "expected_version": 1}
            ).raise_for_status()
            assert client.get(ORDERS, headers=auth_a).status_code == 403
            assert client.get(ORDERS, headers=auth_b).status_code == 200
    finally:
        read_only_orders.dispose()
        reader.dispose()
        owner.dispose()


def test_postgres_upgrade_preserves_authorized_waiting_conversation(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
) -> None:
    """FR-08 / T19 and T20."""
    owner_url, _ = postgres_urls
    owner = create_engine(owner_url)
    key = Fernet.generate_key()
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
        }
    )
    base = "/api/v1/conversations"
    try:
        migrate(owner, "0007")
        with TestClient(
            create_app(
                database_url=owner_url.render_as_string(hide_password=False),
                message_key=key,
                identity=identity,
            )
        ) as client:
            thread = (
                client.post(base, headers=auth_a).raise_for_status().json()["thread_id"]
            )
            path = f"{base}/{thread}/messages"
            client.put(
                CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
            ).raise_for_status()
            asked = (
                client.post(path, headers=auth_a, json={"message": "最近头疼两天"})
                .raise_for_status()
                .json()
            )
            assert asked["missing_slots"] == ["severity"]
            history = client.get(path, headers=auth_a).raise_for_status().json()

        migrate(owner, "head")
        with TestClient(
            create_app(
                database_url=owner_url.render_as_string(hide_password=False),
                message_key=key,
                identity=identity,
            )
        ) as client:
            assert client.get(path, headers=auth_a).raise_for_status().json() == history
            rating = client.put(
                f"{path}/{asked['request_id']}/rating",
                headers=auth_a,
                json={"rating": "helpful"},
            ).raise_for_status()
            assert rating.json() == {"rating": "helpful"}
            issue = client.put(
                f"{path}/{asked['request_id']}/issue",
                headers=auth_a,
                json={"category": "citation"},
            ).raise_for_status()
            assert issue.json() == {"category": "citation"}
            assert (
                client.get(CONSENT, headers=auth_a).raise_for_status().json()["granted"]
                is True
            )
            resumed = (
                client.post(path, headers=auth_a, json={"message": "轻微"})
                .raise_for_status()
                .json()
            )
            assert resumed["missing_slots"] == []
            assert "两天" in resumed["message"]
    finally:
        owner.dispose()


def test_postgres_concurrent_message_replay_saves_one_turn(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
) -> None:
    """FR-01 / T20."""
    owner_url, _ = postgres_urls
    owner = create_engine(owner_url)
    try:
        migrate(owner, "head")
    finally:
        owner.dispose()
    identity = DemoIdentity(
        {UUID(int=1): auth_a["Authorization"].removeprefix("Bearer ")}
    )
    with TestClient(
        create_app(
            database_url=owner_url.render_as_string(hide_password=False),
            message_key=Fernet.generate_key(),
            identity=identity,
        )
    ) as client:
        base = "/api/v1/conversations"
        thread = (
            client.post(base, headers=auth_a).raise_for_status().json()["thread_id"]
        )
        path = f"{base}/{thread}/messages"
        payload = {"message": "合成并发检查", "request_id": str(uuid4())}
        start = Barrier(2, timeout=5)

        def submit() -> dict:
            start.wait()
            return (
                client.post(path, headers=auth_a, json=payload)
                .raise_for_status()
                .json()
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = workers.submit(submit), workers.submit(submit)
            assert first.result() == second.result()
        assert (
            len(client.get(path, headers=auth_a).raise_for_status().json()["items"])
            == 2
        )


class FixedVectorModels:
    model_id = "postgres-synthetic"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, *([0.0] * (EMBEDDING_DIMENSIONS - 1))] for _ in texts]

    def score(self, query: str, passages: list[str]) -> list[float]:
        return [0.9 for _ in passages]


def test_postgres_model_shutdown_and_audit_rollback_over_http(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-02, FR-05, FR-09 / T06, T23, T26."""
    owner_url, reader_url = postgres_urls
    owner = create_engine(owner_url)
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    vectors = FixedVectorModels()
    embedder = Mock(wraps=vectors, model_id=vectors.model_id)
    planner = Mock(wraps=FixtureOrderPlanner())
    control = "/api/v1/admin/model-control"
    search = "/api/v1/knowledge/search"
    query = {"query": "合成索引"}
    natural = {"question": "我最近买过什么？"}
    stop = {"enabled": False, "expected_version": 0}
    disabled = {"enabled": False, "version": 1}
    resume = {"enabled": True, "expected_version": 1}

    def build() -> FastAPI:
        return create_app(
            database_url=owner_url.render_as_string(hide_password=False),
            order_database_url=reader_url.render_as_string(hide_password=False),
            identity=identity,
            operations_admins={UUID(int=2)},
            knowledge_reviewers={UUID(int=2)},
            knowledge_semantic=SemanticRetriever(embedder, vectors),
            order_planner=planner,
            order_clock=lambda: AS_OF,
        )

    def connect(port: int) -> httpx.Client:
        return httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False)

    try:
        migrate(owner, "head")
        assert reader_url.username is not None
        with owner.begin() as connection:
            role = owner.dialect.identifier_preparer.quote(reader_url.username)
            connection.exec_driver_sql(
                f"GRANT SELECT ON products, orders, order_items TO {role}"
            )
        seed_demo_orders(owner, AS_OF)
        with serve_benchmark(build()) as primary_port, connect(primary_port) as primary:
            imported = primary.post(
                ADMIN_KNOWLEDGE,
                headers=auth_b,
                json={
                    "source_key": "synthetic-model-rehearsal",
                    "version": "v1",
                    "title": "合成索引",
                    "source": "合成验收来源",
                    "audience": "general",
                    "effective_at": AS_OF.isoformat(),
                    "chunks": [
                        {"section": "验收", "content": "合成索引仅用于内部验收。"}
                    ],
                },
            ).raise_for_status()
            document = imported.json()["document_id"]
            actions = f"{ADMIN_KNOWLEDGE}/{document}/actions"
            primary.post(
                actions, headers=auth_b, json={"action": "review"}
            ).raise_for_status()
            assert index_document(owner, UUID(document), vectors) == 1
            primary.post(
                actions,
                headers=auth_b,
                json={"action": "publish", "expected_published_id": None},
            ).raise_for_status()
            primary.put(
                CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
            ).raise_for_status()

            with serve_benchmark(build()) as peer_port, connect(peer_port) as peer:
                assert (
                    peer.post(search, json=query)
                    .raise_for_status()
                    .json()["retrieval_mode"]
                    == "semantic"
                )
                peer.post(
                    f"{ORDERS}/query", headers=auth_a, json=natural
                ).raise_for_status()
                embedder.reset_mock()
                planner.reset_mock()
                assert peer.put(control, headers=auth_a, json=stop).status_code == 403
                start = Barrier(2, timeout=5)

                def stop_models(client: httpx.Client) -> dict[str, object]:
                    start.wait()
                    return (
                        client.put(control, headers=auth_b, json=stop)
                        .raise_for_status()
                        .json()
                    )

                with ThreadPoolExecutor(max_workers=2) as workers:
                    assert list(workers.map(stop_models, (primary, peer))) == [
                        disabled,
                        disabled,
                    ]
                assert (
                    peer.put(
                        control, headers=auth_b, json={**resume, "expected_version": 0}
                    ).status_code
                    == 409
                )
                local = peer.post(search, json=query).raise_for_status().json()
                assert local["retrieval_mode"] == "lexical"
                assert [item["document_id"] for item in local["evidence"]] == [document]
                assert (
                    peer.post(
                        f"{ORDERS}/query", headers=auth_a, json=natural
                    ).status_code
                    == 503
                )
                listed = peer.get(ORDERS, headers=auth_a).raise_for_status().json()
                assert [item["product_name"] for item in listed["items"]] == [
                    "合成商品 A"
                ]
                urgent = peer.post(
                    "/api/v1/navigation", json={"message": "胸痛、呼吸困难"}
                )
                assert urgent.raise_for_status().json()["status"] == "urgent_navigation"
                embedder.embed.assert_not_called()
                planner.propose.assert_not_called()

            with owner.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE model_control_events ADD CONSTRAINT rehearsal_failure CHECK (version <> 2)"
                )
            with (
                serve_benchmark(build()) as restarted_port,
                connect(restarted_port) as restarted,
            ):
                assert (
                    restarted.get(control, headers=auth_b).raise_for_status().json()
                    == disabled
                )
                assert (
                    restarted.put(control, headers=auth_b, json=resume).status_code
                    == 503
                )
                assert (
                    primary.get(control, headers=auth_b).raise_for_status().json()
                    == disabled
                )
                audit = primary.get(
                    f"{control}/events", headers=auth_b
                ).raise_for_status()
                assert [event["version"] for event in audit.json()["items"]] == [1]
                with owner.begin() as connection:
                    connection.exec_driver_sql(
                        "ALTER TABLE model_control_events DROP CONSTRAINT rehearsal_failure"
                    )
                assert restarted.put(
                    control, headers=auth_b, json=resume
                ).raise_for_status().json() == {"enabled": True, "version": 2}
                assert (
                    primary.post(search, json=query)
                    .raise_for_status()
                    .json()["retrieval_mode"]
                    == "semantic"
                )
                primary.post(
                    f"{ORDERS}/query", headers=auth_a, json=natural
                ).raise_for_status()
                audit = primary.get(
                    f"{control}/events", headers=auth_b
                ).raise_for_status()
                assert [
                    (event["version"], event["enabled"], event["actor_id"])
                    for event in audit.json()["items"]
                ] == [(2, True, str(UUID(int=2))), (1, False, str(UUID(int=2)))]
    finally:
        owner.dispose()


def test_postgres_concurrent_publication_selects_one_vector_search_version(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
) -> None:
    """FR-04, FR-09 / T01, T20, T21."""
    owner_url, _ = postgres_urls
    owner = create_engine(owner_url)
    actor = UUID(int=1)
    identity = DemoIdentity({actor: auth_a["Authorization"].removeprefix("Bearer ")})
    models = FixedVectorModels()
    try:
        migrate(owner, "head")
        with TestClient(
            create_app(
                database_url=owner_url.render_as_string(hide_password=False),
                identity=identity,
                knowledge_reviewers={actor},
                knowledge_semantic=SemanticRetriever(models, models),
            )
        ) as client:
            candidates: list[str] = []
            for version in ("v1", "v2"):
                imported = client.post(
                    ADMIN_KNOWLEDGE,
                    headers=auth_a,
                    json={
                        "source_key": "synthetic-source",
                        "version": version,
                        "title": "合成知识资料",
                        "source": "合成来源",
                        "audience": "general",
                        "effective_at": AS_OF.isoformat(),
                        "chunks": [
                            {"section": "合成片段", "content": "合成索引资料。"}
                        ],
                    },
                ).raise_for_status()
                candidate = imported.json()["document_id"]
                client.post(
                    f"{ADMIN_KNOWLEDGE}/{candidate}/actions",
                    headers=auth_a,
                    json={"action": "review"},
                ).raise_for_status()
                assert index_document(owner, UUID(candidate), models) == 1
                candidates.append(candidate)
            start = Barrier(2, timeout=5)

            def publish(candidate: str) -> int:
                start.wait()
                return client.post(
                    f"{ADMIN_KNOWLEDGE}/{candidate}/actions",
                    headers=auth_a,
                    json={"action": "publish", "expected_published_id": None},
                ).status_code

            with ThreadPoolExecutor(max_workers=2) as workers:
                statuses = list(workers.map(publish, candidates))
            assert sorted(statuses) == [200, 409]
            winner = candidates[statuses.index(200)]
            search = (
                client.post(
                    "/api/v1/knowledge/search",
                    json={"query": "合成索引"},
                )
                .raise_for_status()
                .json()
            )
            assert search["retrieval_mode"] == "semantic"
            assert [item["document_id"] for item in search["evidence"]] == [winner]
    finally:
        owner.dispose()


def test_postgres_knowledge_rollback_preserves_active_evidence_on_audit_failure(
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-04, FR-09 / T15, T21, T23."""
    owner_url, _ = postgres_urls
    owner = create_engine(owner_url)
    reviewer, operator = UUID(int=1), UUID(int=2)
    identity = DemoIdentity(
        {
            reviewer: auth_a["Authorization"].removeprefix("Bearer "),
            operator: auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    models = FixedVectorModels()

    def build() -> FastAPI:
        return create_app(
            database_url=owner_url.render_as_string(hide_password=False),
            identity=identity,
            knowledge_reviewers={reviewer},
            operations_admins={operator},
            knowledge_semantic=SemanticRetriever(models, models),
        )

    def current_evidence(client: httpx.Client, document: str, version: str) -> str:
        response = (
            client.post("/api/v1/knowledge/search", json={"query": "合成索引"})
            .raise_for_status()
            .json()
        )
        assert response["retrieval_mode"] == "semantic"
        assert [
            (hit["document_id"], hit["version"]) for hit in response["evidence"]
        ] == [(document, version)]
        return response["evidence"][0]["evidence_url"]

    def transition(
        client: httpx.Client, document: str, action: str, **payload: str | None
    ) -> httpx.Response:
        return client.post(
            f"{ADMIN_KNOWLEDGE}/{document}/actions",
            headers=auth_a,
            json={"action": action, **payload},
        )

    try:
        migrate(owner, "head")
        with (
            serve_benchmark(build()) as primary_port,
            serve_benchmark(build()) as peer_port,
            httpx.Client(
                base_url=f"http://127.0.0.1:{primary_port}", trust_env=False
            ) as primary,
            httpx.Client(
                base_url=f"http://127.0.0.1:{peer_port}", trust_env=False
            ) as peer,
        ):
            documents = []
            for version in ("v1", "v2", "v3"):
                imported = primary.post(
                    ADMIN_KNOWLEDGE,
                    headers=auth_a,
                    json={
                        "source_key": "synthetic-rollback",
                        "version": version,
                        "title": "合成索引",
                        "source": "合成回滚验收",
                        "audience": "general",
                        "effective_at": AS_OF.isoformat(),
                        "chunks": [
                            {"section": "验收", "content": f"合成索引版本 {version}。"}
                        ],
                    },
                ).raise_for_status()
                document = imported.json()["document_id"]
                transition(primary, document, "review").raise_for_status()
                assert index_document(owner, UUID(document), models) == 1
                documents.append(document)
            first, second, third = documents
            transition(
                primary, first, "publish", expected_published_id=None
            ).raise_for_status()
            first_url = current_evidence(peer, first, "v1")
            transition(
                primary, second, "publish", expected_published_id=first
            ).raise_for_status()
            second_url = current_evidence(peer, second, "v2")
            assert peer.get(first_url).status_code == 404
            assert (
                transition(
                    primary, first, "rollback", expected_published_id=third
                ).status_code
                == 409
            )

            with owner.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE knowledge_admin_events RENAME TO rehearsal_unavailable_audit"
                )
            failed = transition(
                primary, first, "rollback", expected_published_id=second
            )
            assert failed.status_code == 503
            assert current_evidence(peer, second, "v2") == second_url
            assert peer.get(second_url).status_code == 200
            assert peer.get(first_url).status_code == 404

            with owner.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE rehearsal_unavailable_audit RENAME TO knowledge_admin_events"
                )
            transition(
                primary, first, "rollback", expected_published_id=second
            ).raise_for_status()
            transition(
                peer, first, "rollback", expected_published_id=second
            ).raise_for_status()
            assert current_evidence(peer, first, "v1") == first_url
            assert peer.get(first_url).status_code == 200
            assert peer.get(second_url).status_code == 404
            audit = (
                peer.get("/api/v1/admin/audit/knowledge", headers=auth_b)
                .raise_for_status()
                .json()
            )
            assert [
                (event["document_id"], event["related_document_id"], event["actor_id"])
                for event in audit["items"]
                if event["action"] == "rollback"
            ] == [(first, second, str(reviewer))]

            transition(
                primary, third, "publish", expected_published_id=first
            ).raise_for_status()
            transition(primary, first, "withdraw").raise_for_status()
            assert (
                transition(
                    peer, first, "rollback", expected_published_id=third
                ).status_code
                == 409
            )
            current_evidence(peer, third, "v3")
            assert peer.get(first_url).status_code == 404
    finally:
        owner.dispose()


def test_postgres_restore_replays_privacy_changes_before_resuming_consultation(
    postgres_restore_url: URL,
    postgres_urls: tuple[URL, URL],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01, FR-08 / T18, T19, T27. Source and recovery are disposable."""
    source_url, _ = postgres_urls
    assert postgres_restore_url.database != source_url.database
    assert (postgres_restore_url.host, postgres_restore_url.port) == (
        source_url.host,
        source_url.port,
    )
    owner = create_engine(source_url)
    recovery = create_engine(postgres_restore_url)
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    message_key, profile_key = Fernet.generate_key(), Fernet.generate_key()
    payload = {
        "confirmed": True,
        "consent_version": 1,
        "expected_version": 0,
        "fields": {"age_band": "18_64"},
    }
    order_request = {"message": "我最近买过什么？", "request_id": str(uuid4())}

    def app_client(url: URL) -> TestClient:
        connection = url.render_as_string(hide_password=False)
        return TestClient(
            create_app(
                database_url=connection,
                order_database_url=connection,
                identity=identity,
                message_key=message_key,
                profile_key=profile_key,
                order_clock=lambda: AS_OF,
                order_planner=FixtureOrderPlanner(),
            )
        )

    def message_path(client: TestClient) -> str:
        base = "/api/v1/conversations"
        thread = (
            client.post(base, headers=auth_a).raise_for_status().json()["thread_id"]
        )
        return f"{base}/{thread}/messages"

    def replay_privacy_events(client: TestClient) -> None:
        for path in (CONSENT, PROFILE_CONSENT):
            response = client.put(
                path, headers=auth_a, json={"granted": False, "expected_version": 1}
            ).raise_for_status()
            assert response.json()["version"] == 2
        deletion = client.delete(
            PROFILE, headers=auth_b, params={"expected_version": 1}
        ).raise_for_status()
        assert deletion.json() == {"status": "deleted", "version": 2}

    cleanup_schema: str | None = None
    try:
        migrate(owner, "head")
        seed_demo_orders(owner, AS_OF)
        with owner.connect() as connection:
            schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
        with recovery.connect() as connection:
            assert connection.execute(
                text("SELECT to_regnamespace(:schema) IS NULL"), {"schema": schema}
            ).scalar_one()
            assert connection.exec_driver_sql(
                "SELECT to_regclass('public.alembic_version') IS NULL AND "
                "to_regtype('public.vector') IS NOT NULL"
            ).scalar_one(), "Use a dedicated restore database with pgvector"
        cleanup_schema = schema
        target = postgres_restore_url.update_query_dict(
            {"options": f"-csearch_path={schema},public"}
        )

        with app_client(source_url) as client:
            for headers in (auth_a, auth_b):
                client.put(
                    PROFILE_CONSENT,
                    headers=headers,
                    json={"granted": True, "expected_version": 0},
                ).raise_for_status()
                client.patch(PROFILE, headers=headers, json=payload).raise_for_status()
            client.put(
                CONSENT, headers=auth_a, json={"granted": True, "expected_version": 0}
            ).raise_for_status()
            pending, order = message_path(client), message_path(client)
            waiting = client.post(
                pending, headers=auth_a, json={"message": "最近头疼两天"}
            ).raise_for_status()
            assert waiting.json()["missing_slots"] == ["severity"]
            before = client.post(
                order, headers=auth_a, json=order_request
            ).raise_for_status()
            assert before.json()["lookup"]["orders"][0]["product_name"] == "合成商品 A"
            snapshot = pg_tool(
                source_url, "pg_dump", ["--format=custom", "--schema", schema]
            )
            assert snapshot.startswith(b"PGDMP")
            replay_privacy_events(client)

        pg_tool(
            target,
            "pg_restore",
            ["--single-transaction", "--no-owner", "--no-acl"],
            snapshot,
        )
        with app_client(target) as client:
            # Detect the historical snapshot before making the recovered copy available.
            assert (
                client.get(PROFILE, headers=auth_a).raise_for_status().json()["version"]
                == 1
            )
            assert (
                client.get(PROFILE, headers=auth_b).raise_for_status().json()["version"]
                == 1
            )
            assert client.get(ORDERS, headers=auth_a).status_code == 200
            replay_privacy_events(client)
            replay_privacy_events(client)

            assert client.get(PROFILE, headers=auth_a).status_code == 403
            assert client.get(ORDERS, headers=auth_a).status_code == 403
            restored_profile = (
                client.get(PROFILE, headers=auth_b).raise_for_status().json()
            )
            assert restored_profile["fields"] == {} and restored_profile["version"] == 2
            assert (
                client.patch(PROFILE, headers=auth_b, json=payload).status_code == 409
            )
            replayed = (
                client.post(order, headers=auth_a, json=order_request)
                .raise_for_status()
                .json()["lookup"]
            )
            assert replayed["status"] == "denied" and not replayed.get("orders")
            resumed = (
                client.post(pending, headers=auth_a, json={"message": "轻微"})
                .raise_for_status()
                .json()
            )
            assert resumed["missing_slots"] == [] and "两天" in resumed["message"]

        restored_engine = create_engine(target)
        try:
            with restored_engine.connect() as connection:
                states = connection.exec_driver_sql(
                    "SELECT version, encrypted_fields, confirmed_at FROM user_profiles"
                ).all()
                assert states == [(2, None, None), (2, None, None)]
        finally:
            restored_engine.dispose()
    finally:
        try:
            if cleanup_schema:
                with recovery.begin() as connection:
                    connection.execute(
                        DropSchema(cleanup_schema, cascade=True, if_exists=True)
                    )
        finally:
            recovery.dispose()
            owner.dispose()
