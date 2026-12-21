from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.consent import (
    ConsentScope,
    ConsentState,
    ConsentVersionConflict,
    change_consent,
    lock_consent,
    read_consent,
)
from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider
from healthassist.profiles import clear_revoked_profile


class ConsentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    granted: StrictBool
    expected_version: Annotated[int, Field(strict=True, ge=0, le=2_147_483_646)]


class ConsentResponse(BaseModel):
    scope: ConsentScope
    granted: bool
    version: int


def consent_routes(engine: Engine | None, identity: IdentityProvider) -> APIRouter:
    router = APIRouter(prefix="/api/v1/consents")
    user_from_credentials = authenticated_user(identity)

    def unavailable() -> HTTPException:
        return HTTPException(status_code=503, detail="授权暂不可用", headers=NO_STORE)

    def consent_engine() -> Engine:
        if engine is None:
            raise unavailable()
        return engine

    def present(
        scope: ConsentScope, state: ConsentState, response: Response
    ) -> ConsentResponse:
        response.headers.update(NO_STORE)
        return ConsentResponse(
            scope=scope, granted=state.granted, version=state.version
        )

    @router.get("/{scope}")
    def get_consent(
        scope: ConsentScope,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        database: Annotated[Engine, Depends(consent_engine)],
        response: Response,
    ) -> ConsentResponse:
        try:
            with database.connect() as connection:
                state = read_consent(connection, user_id, scope)
        except SQLAlchemyError:
            raise unavailable() from None
        return present(scope, state, response)

    @router.put("/{scope}")
    def put_consent(
        scope: ConsentScope,
        payload: ConsentUpdate,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        database: Annotated[Engine, Depends(consent_engine)],
        response: Response,
    ) -> ConsentResponse:
        try:
            with database.begin() as connection:
                clear_profile = (
                    scope is ConsentScope.LONG_TERM_PROFILE
                    and not payload.granted
                    and lock_consent(connection, user_id, scope).granted
                )
                state = change_consent(
                    connection,
                    user_id,
                    scope,
                    payload.granted,
                    payload.expected_version,
                )
                if clear_profile:
                    clear_revoked_profile(connection, user_id)
        except ConsentVersionConflict:
            raise HTTPException(
                status_code=409, detail="授权版本已变更，请重新读取", headers=NO_STORE
            ) from None
        except SQLAlchemyError:
            raise unavailable() from None
        return present(scope, state, response)

    return router
