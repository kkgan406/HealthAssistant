from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import create_engine, text

from healthassist import conversation_lookup
from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.knowledge_answer import EvidenceSelector
from healthassist.knowledge_semantic import SemanticRetriever
from healthassist.main import create_app

CONVERSATIONS = "/api/v1/conversations"
CONSENT = "/api/v1/consents/long_term_profile"
PROFILE = "/api/v1/profile"
QUESTION = "什么是合成索引？"


@pytest.fixture
def profile_app(
    app_factory: Callable[[], FastAPI], database_url: str
) -> Callable[[], FastAPI]:
    engine = create_engine(database_url)
    now = datetime.now(UTC)
    try:
        for audience in (Audience.GENERAL, Audience.ADULT, Audience.CHILD):
            document = import_draft(
                engine,
                KnowledgeDraft(
                    source_key=f"profile-fixture-{audience.value}",
                    version="v1",
                    title=f"合成索引 {audience.value}",
                    source="合成测试资料",
                    audience=audience,
                    effective_at=now,
                    chunks=[
                        ChunkDraft(
                            section="演示",
                            content=(
                                f"合成索引及咳嗽演示条目 {audience.value}。"
                                "持续时间三天，自述程度轻微。"
                            ),
                        )
                    ],
                ),
            )
            change_status(engine, document, PublicationStatus.REVIEWED, now)
            change_status(engine, document, PublicationStatus.PUBLISHED, now)
    finally:
        engine.dispose()
    return app_factory


def change_consent(
    client: TestClient, headers: dict[str, str], granted: bool, version: int
) -> None:
    client.put(
        CONSENT,
        headers=headers,
        json={
            "granted": granted,
            "expected_version": version,
        },
    ).raise_for_status()


def set_age(
    client: TestClient, headers: dict[str, str], age_band: str, version: int
) -> None:
    client.patch(
        PROFILE,
        headers=headers,
        json={
            "confirmed": True,
            "expected_version": version,
            "consent_version": 1,
            "fields": {"age_band": age_band},
        },
    ).raise_for_status()


def new_thread(client: TestClient, headers: dict[str, str]) -> str:
    thread = client.post(CONVERSATIONS, headers=headers).raise_for_status().json()
    return f"{CONVERSATIONS}/{thread['thread_id']}/messages"


def knowledge_audiences(response: Response) -> set[str]:
    lookup = response.raise_for_status().json()["lookup"]
    if lookup["kind"] == "compound":
        lookup = lookup["branches"][0]["result"]
    return {item["audience"] for item in lookup["evidence"]}


def test_profile_scope_is_opt_in_and_bound_to_the_owner_and_request_id(
    profile_app: Callable[[], FastAPI],
    auth_a: dict[str, str],
    auth_b: dict[str, str],
) -> None:
    """FR-01, FR-08 / T16, T17, T20."""
    with TestClient(profile_app()) as client:
        change_consent(client, auth_a, True, 0)
        set_age(client, auth_a, "18_64", 0)
        first, second, other = (
            new_thread(client, owner) for owner in (auth_a, auth_a, auth_b)
        )
        payload = {"message": QUESTION, "use_profile": True, "request_id": str(uuid4())}
        assert knowledge_audiences(
            client.post(first, headers=auth_a, json=payload)
        ) == {"general", "adult"}
        assert knowledge_audiences(
            client.post(second, headers=auth_a, json=payload)
        ) == {"general", "adult"}
        assert knowledge_audiences(
            client.post(other, headers=auth_b, json=payload)
        ) == {"general"}
        assert client.post(first, headers=auth_b, json=payload).status_code == 404
        assert (
            client.post(
                first, headers=auth_a, json={**payload, "use_profile": False}
            ).status_code
            == 409
        )
        assert knowledge_audiences(
            client.post(first, headers=auth_a, json={"message": QUESTION})
        ) == {"general"}


def test_profile_correction_and_delete_are_respected_after_graph_restart(
    profile_app: Callable[[], FastAPI],
    auth_a: dict[str, str],
) -> None:
    """FR-08 / T17, T18, T19."""
    with TestClient(profile_app()) as client:
        change_consent(client, auth_a, True, 0)
        set_age(client, auth_a, "18_64", 0)
        path = new_thread(client, auth_a)
        first_payload = {
            "message": QUESTION,
            "use_profile": True,
            "request_id": str(uuid4()),
        }
        assert knowledge_audiences(
            client.post(path, headers=auth_a, json=first_payload)
        ) == {"general", "adult"}
        paused = client.post(
            path,
            headers=auth_a,
            json={
                "message": "咳嗽，上次买的药还能吃吗？",
                "use_profile": True,
            },
        ).raise_for_status()
        assert paused.json()["status"] == "needs_clarification"

    with TestClient(profile_app()) as client:
        set_age(client, auth_a, "under_18", 1)
        resumed = client.post(
            path, headers=auth_a, json={"message": "三天，轻微", "use_profile": True}
        )
        assert knowledge_audiences(resumed) == {"general"}
        replay = client.post(path, headers=auth_a, json=first_payload)
        assert knowledge_audiences(replay) == {"general"}
        assert replay.json()["lookup"]["status"] == "degraded"
        set_age(client, auth_a, "65_plus", 2)
        latest = {**first_payload, "request_id": str(uuid4())}
        assert knowledge_audiences(client.post(path, headers=auth_a, json=latest)) == {
            "general",
            "adult",
        }
        client.delete(
            PROFILE, params={"expected_version": 3}, headers=auth_a
        ).raise_for_status()
        assert knowledge_audiences(client.post(path, headers=auth_a, json=latest)) == {
            "general"
        }


def test_revocation_during_retrieval_discards_profile_scoped_results(
    profile_app: Callable[[], FastAPI],
    auth_a: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-01, FR-08 / T27."""
    with TestClient(profile_app()) as client:
        change_consent(client, auth_a, True, 0)
        set_age(client, auth_a, "18_64", 0)
        path = new_thread(client, auth_a)
        gathered, released = Event(), Event()
        gather = conversation_lookup.gather_knowledge

        def blocked(*args, **kwargs):
            result = gather(*args, **kwargs)
            gathered.set()
            assert released.wait(timeout=4)
            return result

        monkeypatch.setattr(conversation_lookup, "gather_knowledge", blocked)
        payload = {"message": QUESTION, "use_profile": True, "request_id": str(uuid4())}
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, path, headers=auth_a, json=payload)
            try:
                assert gathered.wait(timeout=4)
                change_consent(client, auth_a, False, 1)
            finally:
                released.set()
            result = pending.result(timeout=5)
        assert knowledge_audiences(result) == {"general"}
        assert result.json()["lookup"]["status"] == "degraded"
        change_consent(client, auth_a, True, 2)
        assert knowledge_audiences(client.post(path, headers=auth_a, json=payload)) == {
            "general"
        }


def test_profile_knowledge_uses_local_adapters_and_keeps_raw_fields_out_of_checkpoints(
    profile_app: Callable[[], FastAPI],
    database_url: str,
) -> None:
    """FR-04, FR-08 / T17, T19, T27."""
    token = uuid4().hex
    headers = {"Authorization": f"Bearer {token}"}
    key = Fernet.generate_key()
    semantic = Mock(spec=SemanticRetriever)
    selector = Mock(spec=EvidenceSelector)
    identity = DemoIdentity({uuid4(): token})
    profile_key = Fernet.generate_key()

    def build_app() -> FastAPI:
        return create_app(
            database_url=database_url,
            identity=identity,
            message_key=key,
            profile_key=profile_key,
            knowledge_semantic=semantic,
            evidence_selector=selector,
        )

    with TestClient(build_app()) as client:
        change_consent(client, headers, True, 0)
        set_age(client, headers, "65_plus", 0)
        path = new_thread(client, headers)
        pause = client.post(
            path,
            headers=headers,
            json={
                "message": "咳嗽，上次买的药还能吃吗？",
                "use_profile": True,
            },
        ).raise_for_status()
        assert pause.json()["status"] == "needs_clarification"

    with TestClient(build_app()) as client:
        resumed = client.post(
            path,
            headers=headers,
            json={
                "message": "三天，轻微",
                "use_profile": True,
            },
        )
        assert knowledge_audiences(resumed) == {"general", "adult"}
    semantic.search.assert_not_called()
    selector.select.assert_not_called()

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            snapshots = (
                connection.execute(
                    text(
                        "SELECT dialogue_checkpoint FROM conversation_turns ORDER BY id"
                    )
                )
                .scalars()
                .all()
            )
    finally:
        engine.dispose()
    paused, completed = [Fernet(key).decrypt(blob) for blob in snapshots]
    assert b'"graph_pause":{' in paused
    assert b'"knowledge_profile":{"profile_version":1,"consent_version":1}' in completed
    assert all(
        raw not in snapshot
        for raw in (b"age_band", b"65_plus", b"allergy_status")
        for snapshot in (paused, completed)
    )
