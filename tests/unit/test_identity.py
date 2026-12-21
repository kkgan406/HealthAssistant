from uuid import UUID

import pytest

from healthassist.identity import DemoIdentity

CUSTOMER_A = UUID(int=1)
CUSTOMER_B = UUID(int=2)
TOKEN_A = "synthetic-fixture-token-account-a"
TOKEN_B = "synthetic-fixture-token-account-b"


def test_distinct_credentials_resolve_to_server_side_identities() -> None:
    identity = DemoIdentity({CUSTOMER_A: TOKEN_A, CUSTOMER_B: TOKEN_B})

    assert identity.authenticate(TOKEN_A) == CUSTOMER_A
    assert identity.authenticate(TOKEN_B) == CUSTOMER_B
    assert identity.authenticate(str(CUSTOMER_A)) is None
    assert identity.authenticate("无效") is None


def test_duplicate_demo_credentials_are_rejected() -> None:
    with pytest.raises(ValueError, match="distinct"):
        DemoIdentity({CUSTOMER_A: TOKEN_A, CUSTOMER_B: TOKEN_A})
