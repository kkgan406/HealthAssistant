from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from healthassist.knowledge import PublicationStatus, may_roll_back, may_transition
from healthassist.knowledge_search import search_terms


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        (PublicationStatus.DRAFT, PublicationStatus.REVIEWED, True),
        (PublicationStatus.DRAFT, PublicationStatus.PUBLISHED, False),
        (PublicationStatus.REVIEWED, PublicationStatus.PUBLISHED, True),
        (PublicationStatus.PUBLISHED, PublicationStatus.WITHDRAWN, True),
        (PublicationStatus.WITHDRAWN, PublicationStatus.PUBLISHED, False),
    ],
)
def test_publication_requires_review_and_cannot_republish_withdrawn_version(
    current: PublicationStatus, target: PublicationStatus, allowed: bool
) -> None:
    assert may_transition(current, target) == allowed


def test_search_terms_support_chinese_and_casefold_ascii() -> None:
    assert search_terms(" 订单、订单 Alpha ALPHA ") == ("订单", "alpha")
    assert search_terms("？% ！") == ()


@pytest.mark.parametrize(
    ("status", "superseded_by", "effective_delta", "eligible"),
    [
        (PublicationStatus.WITHDRAWN, UUID(int=1), -1, True),
        (PublicationStatus.WITHDRAWN, None, -1, False),
        (PublicationStatus.WITHDRAWN, UUID(int=2), -1, False),
        (PublicationStatus.WITHDRAWN, UUID(int=1), 1, False),
        (PublicationStatus.REVIEWED, UUID(int=1), -1, False),
    ],
)
def test_rollback_only_restores_an_effective_direct_predecessor(
    status: PublicationStatus,
    superseded_by: UUID | None,
    effective_delta: int,
    eligible: bool,
) -> None:
    """FR-09 / T21."""
    now = datetime(2026, 12, 18, tzinfo=UTC)
    assert (
        may_roll_back(
            status,
            superseded_by,
            UUID(int=1),
            now + timedelta(days=effective_delta),
            now,
        )
        is eligible
    )
