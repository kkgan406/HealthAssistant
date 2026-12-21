from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import create_engine

from healthassist import conversation_lookup
from healthassist.conversation_lookup import ConversationLookup, failed_lookup
from healthassist.orders_api import OrderOperations
from healthassist.telemetry import create_tracer


def test_expired_lookup_does_not_start_knowledge_retrieval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-06 / T10. A spent request budget prevents starting a dependency."""
    monkeypatch.setattr(conversation_lookup, "monotonic", lambda: 10.0)
    gather = Mock(side_effect=conversation_lookup.SemanticUnavailable)
    monkeypatch.setattr(conversation_lookup, "gather_knowledge", gather)
    engine = create_engine("sqlite://")
    lookup = ConversationLookup(
        engine, OrderOperations(Mock(), Mock()), None, None, create_tracer()
    )
    try:
        result = lookup.execute("knowledge", UUID(int=1), "合成查询", deadline=10.0)
        assert result == failed_lookup("knowledge", "timeout")
        gather.assert_not_called()
    finally:
        lookup.close()
        engine.dispose()
