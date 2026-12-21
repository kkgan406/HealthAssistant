from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    model_validator,
)
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from healthassist.http_auth import NO_STORE, authenticated_user
from healthassist.identity import IdentityProvider
from healthassist.profiles import (
    ProfileFields,
    ProfileNotAuthorized,
    ProfileSnapshot,
    ProfileVersionConflict,
    change_profile,
    delete_profile,
    read_profile,
)

MAX_EXPECTED_VERSION = 2_147_483_646


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool
    consent_version: Annotated[
        int, Field(strict=True, ge=1, le=MAX_EXPECTED_VERSION + 1)
    ]
    expected_version: Annotated[int, Field(strict=True, ge=0, le=MAX_EXPECTED_VERSION)]
    fields: ProfileFields

    @model_validator(mode="after")
    def require_confirmation(self) -> Self:
        if not self.confirmed or not self.fields.model_fields_set:
            raise ValueError("Profile update requires user confirmation and fields")
        return self


class ProfileResponse(BaseModel):
    version: int
    consent_version: int
    fields: ProfileFields
    source: Literal["user_confirmed"] | None
    confirmed_at: datetime | None


class ProfileDeletion(BaseModel):
    status: Literal["deleted"] = "deleted"
    version: int


def profile_routes(
    engine: Engine | None, identity: IdentityProvider, cipher: Fernet | None
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/profile")
    user_from_credentials = authenticated_user(identity)

    def unavailable() -> HTTPException:
        return HTTPException(status_code=503, detail="画像暂不可用", headers=NO_STORE)

    def denied() -> HTTPException:
        return HTTPException(status_code=403, detail="长期画像未授权", headers=NO_STORE)

    def stale() -> HTTPException:
        return HTTPException(
            status_code=409, detail="画像或授权版本已变更，请重新读取", headers=NO_STORE
        )

    def present(profile: ProfileSnapshot, response: Response) -> ProfileResponse:
        response.headers.update(NO_STORE)
        return ProfileResponse(
            version=profile.version,
            consent_version=profile.consent_version,
            fields=profile.fields,
            source="user_confirmed" if profile.confirmed_at is not None else None,
            confirmed_at=profile.confirmed_at,
        )

    @router.get("", response_model_exclude_none=True)
    def get_profile(
        user_id: Annotated[UUID, Depends(user_from_credentials)], response: Response
    ) -> ProfileResponse:
        if engine is None or cipher is None:
            raise unavailable()
        try:
            with engine.connect() as connection:
                profile = read_profile(connection, cipher, user_id)
        except ProfileNotAuthorized:
            raise denied() from None
        except (InvalidToken, SQLAlchemyError, ValidationError):
            raise unavailable() from None
        return present(profile, response)

    @router.patch("", response_model_exclude_none=True)
    def patch_profile(
        payload: ProfileUpdate,
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        response: Response,
    ) -> ProfileResponse:
        if engine is None or cipher is None:
            raise unavailable()
        try:
            with engine.begin() as connection:
                profile = change_profile(
                    connection,
                    cipher,
                    user_id,
                    payload.fields,
                    payload.expected_version,
                    payload.consent_version,
                )
        except ProfileNotAuthorized:
            raise denied() from None
        except ProfileVersionConflict:
            raise stale() from None
        except (InvalidToken, SQLAlchemyError, ValidationError):
            raise unavailable() from None
        return present(profile, response)

    @router.delete("")
    def remove_profile(
        user_id: Annotated[UUID, Depends(user_from_credentials)],
        expected_version: Annotated[int, Query(ge=0, le=MAX_EXPECTED_VERSION)],
        response: Response,
    ) -> ProfileDeletion:
        if engine is None:
            raise unavailable()
        try:
            with engine.begin() as connection:
                version = delete_profile(connection, user_id, expected_version)
        except ProfileVersionConflict:
            raise stale() from None
        except SQLAlchemyError:
            raise unavailable() from None
        response.headers.update(NO_STORE)
        return ProfileDeletion(version=version)

    return router
