from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from healthassist.identity import IdentityProvider, IdentityUnavailable

NO_STORE = {"Cache-Control": "no-store"}
bearer_scheme = HTTPBearer(auto_error=False)


def authenticated_user(
    identity: IdentityProvider,
) -> Callable[[HTTPAuthorizationCredentials | None], UUID]:
    def user_from_credentials(
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
        ],
    ) -> UUID:
        try:
            user_id = (
                identity.authenticate(credentials.credentials) if credentials else None
            )
        except IdentityUnavailable:
            raise HTTPException(
                status_code=503, detail="身份认证暂不可用", headers=NO_STORE
            ) from None
        if user_id is None:
            raise HTTPException(
                status_code=401,
                detail="需要有效身份",
                headers={**NO_STORE, "WWW-Authenticate": "Bearer"},
            )
        return user_id

    return user_from_credentials
