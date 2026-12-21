import json
from datetime import date

import httpx
import pytest

from healthassist import order_planner
from healthassist.order_planner import (
    ChatCompletionOrderPlanner,
    OrderPlannerInvalid,
    OrderPlannerUnavailable,
    parse_proposal,
)
from healthassist.orders_query import OrderPeriod


@pytest.mark.parametrize(
    "raw",
    [
        "非 JSON 输出",
        '{"outcome":"query","filters":{"user_id":"other"}}',
        '{"outcome":"query","filters":{"sql":"unapproved SQL text"}}',
        '{"outcome":"query","filters":{"timezone":"UTC","limit":5}}',
        '{"outcome":"unsupported","filters":{"period":"recent"}}',
        '{"outcome":"query","filters":null}',
    ],
)
def test_untrusted_model_output_must_match_whitelisted_schema(raw: str) -> None:
    with pytest.raises(OrderPlannerInvalid):
        parse_proposal(raw)


def test_http_adapter_sends_only_question_and_reference_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"outcome":"query","filters":{"period":"last_month"}}'
                        }
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(provider)) as client:

        def stream(*args, **kwargs):
            assert kwargs.pop("trust_env") is False
            kwargs.pop("timeout")
            return client.stream(*args, **kwargs)

        monkeypatch.setattr(order_planner.httpx, "stream", stream)
        planner = ChatCompletionOrderPlanner(
            "http://127.0.0.1:9000/v1/chat/completions",
            "synthetic-model",
            "synthetic-key",
        )
        proposal = parse_proposal(
            planner.propose("上个月买过什么？", date(2026, 12, 17))
        )
    assert proposal.filters is not None
    assert proposal.filters.period is OrderPeriod.LAST_MONTH
    assert len(received) == 1
    assert received[0].headers["Authorization"] == "Bearer synthetic-key"
    payload = json.loads(received[0].content)
    assert json.loads(payload["messages"][1]["content"]) == {
        "question": "上个月买过什么？",
        "local_date": "2026-12-17",
    }
    assert payload["response_format"] == {"type": "json_object"}


def test_model_http_endpoint_does_not_follow_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urls: list[str] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(
            302, headers={"Location": "https://other.example.test/model"}
        )

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:

        def stream(*args, **kwargs):
            kwargs.pop("trust_env")
            kwargs.pop("timeout")
            return client.stream(*args, **kwargs)

        monkeypatch.setattr(order_planner.httpx, "stream", stream)
        planner = ChatCompletionOrderPlanner(
            "https://orders.example.test/model", "synthetic-model"
        )
        with pytest.raises(OrderPlannerUnavailable):
            planner.propose("合成问题", date(2026, 12, 17))
    assert urls == ["https://orders.example.test/model"]
