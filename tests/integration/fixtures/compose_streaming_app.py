"""Test-only Compose API with an explicitly controlled order planner."""

from datetime import date
from os import environ
from threading import Event
from typing import Annotated
from uuid import UUID

from fastapi import Depends

from healthassist.http_auth import authenticated_user
from healthassist.identity import DemoIdentity
from healthassist.main import create_app
from healthassist.order_planner import OrderPlannerTimeout

released = Event()
identity = DemoIdentity.from_environment(environ)


class ControlledPlanner:
    def propose(self, question: str, local_date: date) -> str:
        if not released.wait(timeout=6):
            raise OrderPlannerTimeout
        released.clear()
        return '{"outcome":"query","filters":{"period":"recent"}}'


app = create_app(
    database_url=environ["HEALTHASSIST_DATABASE_URL"],
    order_database_url=environ["HEALTHASSIST_ORDER_DATABASE_URL"],
    identity=identity,
    message_key=environ["HEALTHASSIST_MESSAGE_KEY"],
    profile_key=environ["HEALTHASSIST_PROFILE_KEY"],
    order_planner=ControlledPlanner(),
    query_limit_settings=environ,
)
test_identity = authenticated_user(identity)


@app.post("/api/v1/_streaming_test/release", include_in_schema=False)
def release_lookup(user_id: Annotated[UUID, Depends(test_identity)]) -> dict[str, bool]:
    released.set()
    return {"released": True}
