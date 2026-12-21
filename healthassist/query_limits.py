from collections.abc import Callable, Mapping
from hmac import digest
from math import ceil, floor
from threading import Lock
from time import monotonic
from typing import Protocol
from uuid import UUID

from fastapi import HTTPException, Request
from sqlalchemy import (
    BigInteger,
    Column,
    Engine,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    text,
)
from sqlalchemy.exc import SQLAlchemyError

from healthassist.http_auth import NO_STORE

DEFAULT_QUERY_LIMIT = 60
WINDOW_SECONDS = 60
SHARED_KEY_ENV = "HEALTHASSIST_QUERY_LIMIT_SHARED_KEY"
metadata = MetaData()
query_quotas = Table(
    "query_quotas",
    metadata,
    Column("bucket", BigInteger, primary_key=True, autoincrement=False),
    Column("subject_key", LargeBinary(32), primary_key=True),
    Column("consumed", Integer, nullable=False),
)
RATE_LIMIT_RESPONSE = {
    "description": "普通请求超过当前窗口的额度",
    "headers": {
        "Retry-After": {
            "description": "距离下个窗口的秒数",
            "schema": {"type": "integer", "minimum": 1},
        }
    },
}


class QueryQuota(Protocol):
    def retry_after(self, subject: str | UUID) -> int | None: ...


class QuotaUnavailable(Exception):
    pass


def configured_limits(settings: Mapping[str, str]) -> tuple[int, int]:
    default = str(DEFAULT_QUERY_LIMIT)
    return (
        int(settings.get("HEALTHASSIST_PUBLIC_QUERIES_PER_MINUTE", default)),
        int(settings.get("HEALTHASSIST_USER_QUERIES_PER_MINUTE", default)),
    )


class QueryRateLimiter:
    def __init__(
        self,
        *,
        public_limit: int = DEFAULT_QUERY_LIMIT,
        user_limit: int = DEFAULT_QUERY_LIMIT,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if min(public_limit, user_limit) < 1:
            raise ValueError("查询限流额度必须为正整数")
        self._public_limit = public_limit
        self._user_limit = user_limit
        self._clock = clock
        self._lock = Lock()
        self._window: int | None = None
        self._counts: dict[str | UUID, int] = {}

    @classmethod
    def from_environment(cls, settings: Mapping[str, str]) -> "QueryRateLimiter":
        public_limit, user_limit = configured_limits(settings)
        return cls(public_limit=public_limit, user_limit=user_limit)

    def retry_after(self, subject: str | UUID) -> int | None:
        limit = self._user_limit if isinstance(subject, UUID) else self._public_limit
        with self._lock:
            now = self._clock()
            window = floor(now / WINDOW_SECONDS)
            if window != self._window:
                self._counts.clear()
                self._window = window
            count = self._counts.get(subject, 0)
            if count >= limit:
                return ceil((window + 1) * WINDOW_SECONDS - now)
            self._counts[subject] = count + 1
            return None


def require_query_quota(limiter: QueryQuota, subject: str | UUID) -> None:
    try:
        retry_after = limiter.retry_after(subject)
    except QuotaUnavailable:
        raise HTTPException(
            status_code=503, detail="查询限流服务暂不可用", headers=NO_STORE
        ) from None
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="请求过于频繁，请稍后再试。",
            headers={**NO_STORE, "Retry-After": str(retry_after)},
        )


def require_public_quota(limiter: QueryQuota, request: Request) -> None:
    require_query_quota(limiter, request.client.host if request.client else "")


def quota_bucket_key(secret: bytes, subject: str | UUID) -> bytes:
    scope = "account" if isinstance(subject, UUID) else "visitor"
    return digest(secret, f"{scope}:{subject}".encode(), "sha256")


ADMIT_QUERY = text("""
    WITH current_window AS (
        SELECT clock_timestamp() AS moment
    ), window_state AS (
        SELECT CAST(floor(extract(epoch FROM moment) / :seconds) AS bigint) AS bucket,
               extract(epoch FROM moment) AS epoch
        FROM current_window
    ), pruned AS (
        DELETE FROM query_quotas AS quota
        USING (
            SELECT old.bucket, old.subject_key
            FROM query_quotas AS old
            WHERE old.bucket < (SELECT bucket FROM window_state)
            ORDER BY old.bucket, old.subject_key
            LIMIT 16 FOR UPDATE SKIP LOCKED
        ) AS expired
        WHERE quota.bucket = expired.bucket AND quota.subject_key = expired.subject_key
    ), admitted AS (
        INSERT INTO query_quotas (bucket, subject_key, consumed)
        SELECT bucket, :subject_key, 1 FROM window_state
        ON CONFLICT (bucket, subject_key)
        DO UPDATE SET consumed = query_quotas.consumed + 1
        WHERE query_quotas.consumed < :limit
        RETURNING consumed
    )
    SELECT CASE WHEN EXISTS (SELECT 1 FROM admitted) THEN NULL
                ELSE greatest(1, ceil((bucket + 1) * :seconds - epoch)) END
    FROM window_state
""")


class PostgresQueryRateLimiter:
    def __init__(
        self, engine: Engine, key: bytes, *, public_limit: int, user_limit: int
    ) -> None:
        if engine.dialect.name != "postgresql" or len(key) != 32:
            raise ValueError("共享查询限流需要 PostgreSQL 和 32 字节密钥")
        if min(public_limit, user_limit) < 1:
            raise ValueError("查询限流额度必须为正整数")
        self._engine = engine
        self._key = key
        self._public_limit = public_limit
        self._user_limit = user_limit

    def retry_after(self, subject: str | UUID) -> int | None:
        limit = self._user_limit if isinstance(subject, UUID) else self._public_limit
        try:
            with self._engine.begin() as connection:
                connection.exec_driver_sql("SET LOCAL statement_timeout = '1s'")
                retry_after = connection.execute(
                    ADMIT_QUERY,
                    {
                        "seconds": WINDOW_SECONDS,
                        "subject_key": quota_bucket_key(self._key, subject),
                        "limit": limit,
                    },
                ).scalar_one()
        except SQLAlchemyError:
            raise QuotaUnavailable from None
        return int(retry_after) if retry_after is not None else None


def configured_query_quota(
    settings: Mapping[str, str], engine: Engine | None
) -> QueryQuota:
    if SHARED_KEY_ENV not in settings:
        return QueryRateLimiter.from_environment(settings)
    encoded = settings[SHARED_KEY_ENV]
    if len(encoded) != 64 or engine is None:
        raise ValueError("共享查询限流需要 PostgreSQL 和 64 位十六进制密钥")
    try:
        key = bytes.fromhex(encoded)
    except ValueError:
        raise ValueError("共享查询限流密钥必须为十六进制") from None
    public_limit, user_limit = configured_limits(settings)
    return PostgresQueryRateLimiter(
        engine, key, public_limit=public_limit, user_limit=user_limit
    )
