from datetime import UTC, datetime, timedelta
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from healthassist.handoff import HandoffReceipt, HandoffSummary, HandoffUnavailable
from healthassist.identity import DemoIdentity
from healthassist.knowledge import (
    Audience,
    ChunkDraft,
    KnowledgeDraft,
    PublicationStatus,
    change_status,
    import_draft,
)
from healthassist.main import create_app


def open_handoff_turn(client: TestClient, auth: dict[str, str], message: str) -> str:
    thread = (
        client.post("/api/v1/conversations", headers=auth)
        .raise_for_status()
        .json()["thread_id"]
    )
    base = f"/api/v1/conversations/{thread}/messages"
    response = client.post(
        base, headers=auth, json={"message": message}
    ).raise_for_status()
    return f"{base}/{response.json()['request_id']}/handoff"


def test_m6_t04_default_deployment_reports_no_handoff_destination(
    client: TestClient, auth_a: dict[str, str], auth_b: dict[str, str]
) -> None:
    path = open_handoff_turn(client, auth_a, "最近头疼两天")
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth_b).status_code == 404
    preview = client.get(path, headers=auth_a).raise_for_status()
    assert preview.json() == {"status": "unavailable", "summary": None}
    assert preview.headers["Cache-Control"] == "no-store"
    result = client.post(
        path,
        headers=auth_a,
        json={"confirmed": True, "summary": {"text": "合成预览", "sources": []}},
    )
    assert result.status_code == 503
    assert "ticket_id" not in result.json()


def test_m6_t04_handoff_sends_only_confirmed_current_summary_and_sources(
    database_url: str, auth_a: dict[str, str], auth_b: dict[str, str]
) -> None:
    deliveries: dict[UUID, HandoffSummary] = {}

    class SyntheticSupport:
        fail = False

        def submit(self, key: UUID, summary: HandoffSummary) -> HandoffReceipt:
            if self.fail:
                raise HandoffUnavailable
            deliveries.setdefault(key, summary)
            return HandoffReceipt(ticket_id="synthetic-ticket-1", status="queued")

    provider = SyntheticSupport()
    identity = DemoIdentity(
        {
            UUID(int=1): auth_a["Authorization"].removeprefix("Bearer "),
            UUID(int=2): auth_b["Authorization"].removeprefix("Bearer "),
        }
    )
    engine = create_engine(database_url)
    now = datetime.now(UTC)
    try:
        document = import_draft(
            engine,
            KnowledgeDraft(
                source_key="synthetic-handoff",
                version="v1",
                title="合成索引说明",
                source="合成发布来源",
                audience=Audience.GENERAL,
                effective_at=now - timedelta(days=1),
                chunks=[
                    ChunkDraft(section="合成", content="合成索引说明仅用于本机验收。")
                ],
            ),
        )
        change_status(engine, document, PublicationStatus.REVIEWED, now)
        change_status(engine, document, PublicationStatus.PUBLISHED, now)
        with TestClient(
            create_app(
                database_url=database_url,
                identity=identity,
                message_key=Fernet.generate_key(),
                handoff_provider=provider,
            )
        ) as client:
            path = open_handoff_turn(client, auth_a, "什么是合成索引说明？")
            preview = client.get(path, headers=auth_a).raise_for_status().json()
            assert preview["status"] == "available"
            assert preview["summary"] == {
                "text": "用户希望人工协助处理本轮知识咨询。",
                "sources": [
                    {"title": "合成索引说明", "source": "合成发布来源", "version": "v1"}
                ],
            }
            summary = preview["summary"]
            confirmed = {"confirmed": True, "summary": summary}
            assert client.post(path, headers=auth_b, json=confirmed).status_code == 404
            assert (
                client.post(
                    path, headers=auth_a, json={**confirmed, "confirmed": False}
                ).status_code
                == 422
            )
            forged = {**summary, "text": "伪造合成内容"}
            assert (
                client.post(
                    path, headers=auth_a, json={**confirmed, "summary": forged}
                ).status_code
                == 409
            )
            assert deliveries == {}
            provider.fail = True
            unavailable = client.post(path, headers=auth_a, json=confirmed)
            assert unavailable.status_code == 503
            assert "ticket_id" not in unavailable.json() and deliveries == {}
            provider.fail = False
            for _ in range(2):
                receipt = client.post(
                    path, headers=auth_a, json=confirmed
                ).raise_for_status()
                assert receipt.json() == {
                    "ticket_id": "synthetic-ticket-1",
                    "status": "queued",
                }
            assert len(deliveries) == 1
            assert list(deliveries.values()) == [HandoffSummary.model_validate(summary)]
            change_status(engine, document, PublicationStatus.WITHDRAWN, now)
            assert client.post(path, headers=auth_a, json=confirmed).status_code == 409
            assert client.get(path, headers=auth_a).json()["summary"]["sources"] == []
            assert len(deliveries) == 1
    finally:
        engine.dispose()
