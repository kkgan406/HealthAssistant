from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import Column, Engine, MetaData, Table, Uuid, insert, select
from sqlalchemy.exc import SQLAlchemyError

from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider

metadata = MetaData()
conversations = Table(
    "conversations",
    metadata,
    Column("thread_id", Uuid, primary_key=True),
    Column("user_id", Uuid, nullable=False),
)


class ConversationResponse(BaseModel):
    thread_id: UUID


def conversation_routes(engine: Engine | None, identity: IdentityProvider) -> APIRouter:
    router = APIRouter(prefix="/api/v1/conversations")
    user_from_credentials = authenticated_user(identity)

    def unavailable() -> HTTPException:
        return HTTPException(status_code=503, detail="会话暂不可用", headers=NO_STORE)

    def conversation_engine() -> Engine:
        if engine is None:
            raise unavailable()
        return engine

    @router.post("", status_code=201)
    def create_conversation(
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        database: Annotated[Engine, Depends(conversation_engine)],
        response: Response,
    ) -> ConversationResponse:
        thread_id = uuid4()
        try:
            with database.begin() as connection:
                connection.execute(
                    insert(conversations).values(thread_id=thread_id, user_id=user_id)
                )
        except SQLAlchemyError:
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return ConversationResponse(thread_id=thread_id)

    @router.get("/{thread_id}")
    def get_conversation(
        thread_id: UUID,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        database: Annotated[Engine, Depends(conversation_engine)],
        response: Response,
    ) -> ConversationResponse:
        query = select(conversations.c.thread_id).where(
            conversations.c.thread_id == thread_id,
            conversations.c.user_id == user_id,
        )
        try:
            with database.connect() as connection:
                owned_thread_id = connection.execute(query).scalar_one_or_none()
        except SQLAlchemyError:
            raise unavailable() from None
        if owned_thread_id is None:
            raise HTTPException(status_code=404, detail="会话不存在", headers=NO_STORE)
        response.headers.update(NO_STORE)
        return ConversationResponse(thread_id=owned_thread_id)

    return router
