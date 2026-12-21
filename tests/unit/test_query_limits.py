from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest

from healthassist.query_limits import QueryRateLimiter, quota_bucket_key


def test_quota_resets_at_minute_boundary_and_keeps_keys_separate() -> None:
    now = 59.5
    limiter = QueryRateLimiter(public_limit=1, user_limit=2, clock=lambda: now)
    user = UUID(int=1)
    assert limiter.retry_after("local-a") is None
    assert limiter.retry_after("local-a") == 1
    assert limiter.retry_after("local-b") is None
    assert limiter.retry_after(user) is None
    assert limiter.retry_after(user) is None
    assert limiter.retry_after(user) == 1

    now = 60
    assert limiter.retry_after("local-a") is None
    assert limiter.retry_after("local-a") == 60
    assert limiter.retry_after(user) is None


def test_concurrent_admission_never_exceeds_subject_quota() -> None:
    limiter = QueryRateLimiter(user_limit=3, clock=lambda: 0)
    with ThreadPoolExecutor(max_workers=12) as workers:
        results = list(workers.map(limiter.retry_after, [UUID(int=1)] * 24))
    assert results.count(None) == 3
    assert results.count(60) == 21


def test_configuration_requires_a_positive_quota() -> None:
    with pytest.raises(ValueError):
        QueryRateLimiter(public_limit=0)


def test_shared_bucket_identity_separates_scopes_and_deployments() -> None:
    subject = UUID(int=1)
    secret = b"synthetic-key-for-test-only-12345"
    assert len(quota_bucket_key(secret, subject)) == 32
    assert quota_bucket_key(secret, subject) == quota_bucket_key(secret, subject)
    assert quota_bucket_key(secret, subject) != quota_bucket_key(secret, str(subject))
    assert quota_bucket_key(secret, subject) != quota_bucket_key(
        b"other-test-key", subject
    )
