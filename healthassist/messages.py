from dataclasses import dataclass
from typing import Literal, TypedDict
from uuid import UUID, uuid4

from cryptography.fernet import Fernet
from sqlalchemy import (
    CheckConstraint,
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    func,
    select,
    update,
)

from healthassist.conversations import conversations, metadata
from healthassist.conversation_lookup import (
    ConversationLookup,
    StoredCompoundLookup,
    StoredLookup,
)
from healthassist.dialogue import (
    DialogueCheckpoint,
    DialogueTurn,
    medication_consultation_turn,
    run_dialogue,
)

HISTORY_TURN_LIMIT = 25
conversation_turns = Table(
    "conversation_turns",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("thread_id", Uuid, ForeignKey("conversations.thread_id"), nullable=False),
    Column("request_id", Uuid, nullable=False),
    Column("user_message_id", Uuid, nullable=False),
    Column("assistant_message_id", Uuid, nullable=False),
    Column("user_content", LargeBinary, nullable=False),
    Column("assistant_content", LargeBinary, nullable=False),
    Column("dialogue_checkpoint", LargeBinary),
    Column(
        "rating",
        String(16),
        CheckConstraint("rating IN ('helpful', 'not_helpful')", name="ck_turn_rating"),
    ),
    Column(
        "issue_category",
        String(16),
        CheckConstraint(
            "issue_category IN ('reply', 'citation', 'orders', 'interface')",
            name="ck_turn_issue_category",
        ),
    ),
    Column(
        "created_at", DateTime(timezone=True), server_default=func.now(), nullable=False
    ),
    UniqueConstraint("thread_id", "request_id", name="uq_turns_thread_request"),
)
Index("ix_turns_thread_id", conversation_turns.c.thread_id, conversation_turns.c.id)
RatingValue = Literal["helpful", "not_helpful"]
IssueCategory = Literal["reply", "citation", "orders", "interface"]


class RatingChange(TypedDict):
    rating: RatingValue


class IssueChange(TypedDict):
    issue_category: IssueCategory


class RequestIdConflict(Exception):
    pass


class ConversationNotFound(Exception):
    pass


class ConversationAdvanced(Exception):
    pass


@dataclass(frozen=True)
class TurnSubmission:
    user_id: UUID
    thread_id: UUID
    request_id: UUID
    message: str
    use_profile: bool = False
    medication_consultation: bool = False


@dataclass(frozen=True)
class PreparedLookup:
    previous_turn_id: int | None
    turn: DialogueTurn


@dataclass(frozen=True)
class HistoryMessage:
    message_id: UUID
    request_id: UUID
    role: Literal["user", "assistant"]
    content: str


def save_turn_feedback(
    connection: Connection,
    user_id: UUID,
    thread_id: UUID,
    request_id: UUID,
    change: RatingChange | IssueChange,
) -> bool:
    owned = (
        select(conversations.c.thread_id)
        .where(
            conversations.c.thread_id == thread_id, conversations.c.user_id == user_id
        )
        .exists()
    )
    turns = conversation_turns.c
    updated = connection.execute(
        update(conversation_turns)
        .where(turns.thread_id == thread_id, turns.request_id == request_id, owned)
        .values(**change)
        .returning(turns.id)
    ).scalar_one_or_none()
    return updated is not None


def replay_reply(message: str, stored_message: str, stored_reply: str) -> str:
    if message != stored_message:
        raise RequestIdConflict
    return stored_reply


def read_turn_replay(
    connection: Connection,
    cipher: Fernet,
    submission: TurnSubmission,
) -> DialogueTurn | None:
    turns = conversation_turns.c
    replay = connection.execute(
        select(
            turns.user_content, turns.assistant_content, turns.dialogue_checkpoint
        ).where(
            turns.thread_id == submission.thread_id,
            turns.request_id == submission.request_id,
        )
    ).one_or_none()
    if replay is None:
        return None
    reply = replay_reply(
        submission.message,
        cipher.decrypt(replay.user_content).decode(),
        cipher.decrypt(replay.assistant_content).decode(),
    )
    checkpoint = (
        DialogueCheckpoint.model_validate_json(
            cipher.decrypt(replay.dialogue_checkpoint)
        )
        if replay.dialogue_checkpoint is not None
        else DialogueCheckpoint()
    )
    if checkpoint.use_profile != submission.use_profile:
        raise RequestIdConflict
    return DialogueTurn(checkpoint=checkpoint, message=reply)


def lock_conversation(connection: Connection, submission: TurnSubmission) -> None:
    owner = (
        conversations.c.thread_id == submission.thread_id,
        conversations.c.user_id == submission.user_id,
    )
    if connection.dialect.name == "sqlite":
        # Acquire the SQLite writer lock before reading the conversation state.
        lock = (
            update(conversations)
            .where(*owner)
            .values(thread_id=conversations.c.thread_id)
            .returning(conversations.c.thread_id)
        )
    else:
        lock = select(conversations.c.thread_id).where(*owner).with_for_update()
    if connection.execute(lock).scalar_one_or_none() is None:
        raise ConversationNotFound


def prepare_turn(
    connection: Connection, cipher: Fernet, submission: TurnSubmission
) -> DialogueTurn | PreparedLookup:
    lock_conversation(connection, submission)
    replay = read_turn_replay(connection, cipher, submission)
    if submission.medication_consultation:
        turn = medication_consultation_turn()
        turn.checkpoint.use_profile = submission.use_profile
        if replay is None:
            save_turn(connection, cipher, submission, turn)
        return turn
    if replay is not None:
        return replay

    turns = conversation_turns.c
    latest = connection.execute(
        select(turns.id, turns.dialogue_checkpoint)
        .where(turns.thread_id == submission.thread_id)
        .order_by(turns.id.desc())
        .limit(1)
    ).one_or_none()
    checkpoint = (
        DialogueCheckpoint.model_validate_json(
            cipher.decrypt(latest.dialogue_checkpoint)
        )
        if latest is not None and latest.dialogue_checkpoint is not None
        else DialogueCheckpoint()
    )
    turn = run_dialogue(
        checkpoint.state,
        submission.message,
        thread_id=submission.thread_id,
        resume=checkpoint.graph_pause,
    )
    turn.checkpoint.use_profile = submission.use_profile
    if turn.dispatch is not None:
        return PreparedLookup(latest.id if latest is not None else None, turn)
    save_turn(connection, cipher, submission, turn)
    return turn


def complete_lookup(
    connection: Connection,
    cipher: Fernet,
    submission: TurnSubmission,
    prepared: PreparedLookup,
    lookup: StoredLookup | StoredCompoundLookup,
    lookups: ConversationLookup,
) -> DialogueTurn:
    lock_conversation(connection, submission)
    replay = read_turn_replay(connection, cipher, submission)
    if replay is not None:
        return replay
    turns = conversation_turns.c
    latest_id = connection.execute(
        select(turns.id)
        .where(turns.thread_id == submission.thread_id)
        .order_by(turns.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest_id != prepared.previous_turn_id:
        raise ConversationAdvanced
    turn = prepared.turn
    turn.checkpoint.lookup = lookups.discard_stale_profile(
        connection, submission.user_id, lookup
    )
    save_turn(connection, cipher, submission, turn)
    return turn


def save_turn(
    connection: Connection,
    cipher: Fernet,
    submission: TurnSubmission,
    turn: DialogueTurn,
) -> None:
    connection.execute(
        conversation_turns.insert().values(
            thread_id=submission.thread_id,
            request_id=submission.request_id,
            user_message_id=uuid4(),
            assistant_message_id=uuid4(),
            user_content=cipher.encrypt(submission.message.encode()),
            assistant_content=cipher.encrypt(turn.message.encode()),
            dialogue_checkpoint=cipher.encrypt(
                turn.checkpoint.model_dump_json().encode()
            ),
        )
    )


def read_message_history(
    connection: Connection, cipher: Fernet, user_id: UUID, thread_id: UUID
) -> list[HistoryMessage]:
    turns = conversation_turns.c
    rows = connection.execute(
        select(
            turns.request_id,
            turns.user_message_id,
            turns.assistant_message_id,
            turns.user_content,
            turns.assistant_content,
        )
        .select_from(conversations.outerjoin(conversation_turns))
        .where(
            conversations.c.thread_id == thread_id, conversations.c.user_id == user_id
        )
        .order_by(turns.id.desc())
        .limit(HISTORY_TURN_LIMIT)
    ).all()
    if not rows:
        raise ConversationNotFound

    history: list[HistoryMessage] = []
    for (
        request_id,
        user_message_id,
        assistant_message_id,
        user_content,
        assistant_content,
    ) in reversed(rows):
        if request_id is not None:
            history.append(
                HistoryMessage(
                    user_message_id,
                    request_id,
                    "user",
                    cipher.decrypt(user_content).decode(),
                )
            )
            history.append(
                HistoryMessage(
                    assistant_message_id,
                    request_id,
                    "assistant",
                    cipher.decrypt(assistant_content).decode(),
                )
            )
    return history
