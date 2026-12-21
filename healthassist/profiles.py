from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import (
    Column,
    Connection,
    DateTime,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Uuid,
    select,
    update,
)

from healthassist.consent import ConsentScope, conflict_inserts, consents, lock_consent

AgeBand = Literal["under_18", "18_64", "65_plus"]
AllergyStatus = Literal["unknown", "none_reported", "reported"]

metadata = MetaData()
user_profiles = Table(
    "user_profiles",
    metadata,
    Column("user_id", Uuid, primary_key=True),
    Column("version", Integer, nullable=False),
    Column("encrypted_fields", LargeBinary),
    Column("confirmed_at", DateTime(timezone=True)),
)


class ProfileNotAuthorized(Exception):
    pass


class ProfileVersionConflict(Exception):
    pass


class ProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    age_band: AgeBand | None = None
    allergy_status: AllergyStatus | None = None


def supports_adult_evidence(fields: ProfileFields) -> bool:
    return fields.age_band in ("18_64", "65_plus")


def merge_profile_fields(
    current: ProfileFields, changes: ProfileFields
) -> ProfileFields:
    return current.model_copy(update=changes.model_dump(exclude_unset=True))


class EncryptedProfile(BaseModel):
    subject: UUID
    version: int
    fields: ProfileFields


@dataclass(frozen=True)
class StoredProfile:
    version: int
    encrypted_fields: bytes | None
    confirmed_at: datetime | None

    def open(self, cipher: Fernet, user_id: UUID) -> ProfileFields:
        if self.encrypted_fields is None:
            return ProfileFields()
        payload = EncryptedProfile.model_validate_json(
            cipher.decrypt(self.encrypted_fields)
        )
        if payload.subject != user_id or payload.version != self.version:
            raise InvalidToken
        return payload.fields


@dataclass(frozen=True)
class ProfileSnapshot:
    version: int
    consent_version: int
    fields: ProfileFields
    confirmed_at: datetime | None


class ProfileRevision(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_version: int
    consent_version: int


def read_profile(
    connection: Connection, cipher: Fernet, user_id: UUID
) -> ProfileSnapshot:
    profile = user_profiles.c
    consent = consents.c
    row = connection.execute(
        select(
            profile.version,
            profile.encrypted_fields,
            profile.confirmed_at,
            consent.version,
        )
        .select_from(
            consents.outerjoin(user_profiles, consent.user_id == profile.user_id)
        )
        .where(
            consent.user_id == user_id,
            consent.scope == ConsentScope.LONG_TERM_PROFILE.value,
            consent.granted.is_(True),
        )
    ).one_or_none()
    if row is None:
        raise ProfileNotAuthorized
    version, ciphertext, confirmed_at, consent_version = row
    stored = StoredProfile(version or 0, ciphertext, confirmed_at)
    if confirmed_at is not None and confirmed_at.tzinfo is None:
        confirmed_at = confirmed_at.replace(tzinfo=UTC)
    return ProfileSnapshot(
        stored.version, consent_version, stored.open(cipher, user_id), confirmed_at
    )


def read_adult_profile_revision(
    connection: Connection, cipher: Fernet, user_id: UUID
) -> ProfileRevision | None:
    try:
        profile = read_profile(connection, cipher, user_id)
    except (ProfileNotAuthorized, InvalidToken, ValidationError):
        return None
    if not supports_adult_evidence(profile.fields):
        return None
    return ProfileRevision(
        profile_version=profile.version, consent_version=profile.consent_version
    )


def lock_profile(connection: Connection, user_id: UUID) -> StoredProfile:
    profile = user_profiles.c
    create = conflict_inserts[connection.dialect.name]
    connection.execute(
        create(user_profiles)
        .values(user_id=user_id, version=0)
        .on_conflict_do_nothing(index_elements=[profile.user_id])
    )
    row = connection.execute(
        select(profile.version, profile.encrypted_fields, profile.confirmed_at)
        .where(profile.user_id == user_id)
        .with_for_update()
    ).one()
    return StoredProfile(*row)


def change_profile(
    connection: Connection,
    cipher: Fernet,
    user_id: UUID,
    changes: ProfileFields,
    expected_version: int,
    consent_version: int,
) -> ProfileSnapshot:
    consent = lock_consent(connection, user_id, ConsentScope.LONG_TERM_PROFILE)
    if not consent.granted:
        raise ProfileNotAuthorized
    if consent.version != consent_version:
        raise ProfileVersionConflict
    stored = lock_profile(connection, user_id)
    current = stored.open(cipher, user_id)
    fields = merge_profile_fields(current, changes)
    if fields == current and stored.version - expected_version in (0, 1):
        confirmed_at = stored.confirmed_at
        if confirmed_at is not None and confirmed_at.tzinfo is None:
            confirmed_at = confirmed_at.replace(tzinfo=UTC)
        return ProfileSnapshot(stored.version, consent_version, current, confirmed_at)
    if stored.version != expected_version:
        raise ProfileVersionConflict

    version = stored.version + 1
    ciphertext, confirmed_at = None, None
    if fields.model_dump(exclude_none=True):
        encrypted = EncryptedProfile(subject=user_id, version=version, fields=fields)
        ciphertext = cipher.encrypt(encrypted.model_dump_json().encode())
        confirmed_at = datetime.now(UTC)
    connection.execute(
        update(user_profiles)
        .where(user_profiles.c.user_id == user_id)
        .values(version=version, encrypted_fields=ciphertext, confirmed_at=confirmed_at)
    )
    return ProfileSnapshot(version, consent_version, fields, confirmed_at)


def delete_profile(connection: Connection, user_id: UUID, expected_version: int) -> int:
    lock_consent(connection, user_id, ConsentScope.LONG_TERM_PROFILE)
    stored = lock_profile(connection, user_id)
    if stored.version == expected_version + 1 and stored.encrypted_fields is None:
        return stored.version
    if stored.version != expected_version:
        raise ProfileVersionConflict
    connection.execute(
        update(user_profiles)
        .where(user_profiles.c.user_id == user_id)
        .values(version=stored.version + 1, encrypted_fields=None, confirmed_at=None)
    )
    return stored.version + 1


def clear_revoked_profile(connection: Connection, user_id: UUID) -> None:
    # The caller keeps the corresponding consent row locked until commit.
    profile = user_profiles.c
    connection.execute(
        update(user_profiles)
        .where(profile.user_id == user_id, profile.encrypted_fields.is_not(None))
        .values(version=profile.version + 1, encrypted_fields=None, confirmed_at=None)
    )
