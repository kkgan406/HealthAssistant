from datetime import UTC, datetime
from uuid import uuid4

from healthassist import dialogue
from healthassist.conversation_lookup import LookupResult, StoredLookup
from healthassist.handoff import build_handoff_summary, public_source_ids
from healthassist.knowledge import Audience
from healthassist.knowledge_search import EvidenceHit
from healthassist.profiles import ProfileRevision


def test_handoff_summary_uses_fixed_text_without_dialogue_slots() -> None:
    checkpoint = dialogue.DialogueCheckpoint(
        route="orders", missing_slots=["duration"], use_profile=True
    )
    summary = build_handoff_summary(checkpoint, [])
    assert summary.model_dump() == {
        "text": "用户希望人工协助核对本人订单查询。",
        "sources": [],
    }


def test_handoff_excludes_personalized_and_non_general_sources() -> None:
    general_id = uuid4()
    general = EvidenceHit(
        evidence_id=general_id,
        chunk_id=general_id,
        document_id=uuid4(),
        title="通用合成资料",
        section="合成段落",
        source="合成来源",
        version="v1",
        audience=Audience.GENERAL,
        effective_at=datetime.now(UTC),
        content="合成正文",
        evidence_url="/api/v1/evidence/example",
        score=1,
    )
    adult = general.model_copy(
        update={"audience": Audience.ADULT, "evidence_id": uuid4()}
    )
    stored = StoredLookup(
        result=LookupResult(
            kind="knowledge",
            status="completed",
            evidence=[general, adult, general],
        )
    )
    checkpoint = dialogue.DialogueCheckpoint(route="knowledge", lookup=stored)
    assert public_source_ids(checkpoint) == [general_id]
    assert public_source_ids(checkpoint.model_copy(update={"use_profile": True})) == []
    personalized = stored.model_copy(
        update={
            "knowledge_profile": ProfileRevision(profile_version=1, consent_version=1),
        }
    )
    assert (
        public_source_ids(checkpoint.model_copy(update={"lookup": personalized})) == []
    )
