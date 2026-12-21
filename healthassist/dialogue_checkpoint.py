from typing import Literal, cast
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Interrupt
from pydantic import BaseModel, ConfigDict, JsonValue

INTERRUPT_CHANNEL = "__interrupt__"


class DialogueResumeError(Exception):
    pass


class GraphPause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: UUID
    interrupt_id: str
    format_version: Literal[1] = 1
    checkpoint: dict[str, JsonValue]
    metadata: dict[str, JsonValue]
    parent_id: str | None
    task_id: str
    prompt: dict[str, JsonValue]


def graph_config(thread_id: UUID, checkpoint_id: str | None = None) -> RunnableConfig:
    configurable = {"thread_id": str(thread_id), "checkpoint_ns": ""}
    if checkpoint_id is not None:
        configurable["checkpoint_id"] = checkpoint_id
    return {"configurable": configurable}


def capture_pause(saver: InMemorySaver, thread_id: UUID) -> GraphPause:
    saved = saver.get_tuple(graph_config(thread_id))
    if saved is None or not saved.pending_writes or len(saved.pending_writes) != 1:
        raise DialogueResumeError("Expected one waiting graph task")
    task_id, channel, writes = saved.pending_writes[0]
    if (
        channel != INTERRUPT_CHANNEL
        or not isinstance(writes, (list, tuple))
        or len(writes) != 1
        or not isinstance(writes[0], Interrupt)
        or not isinstance(writes[0].value, dict)
    ):
        raise DialogueResumeError("Unexpected graph interrupt")
    signal = writes[0]
    parent_id = (saved.parent_config or {}).get("configurable", {}).get("checkpoint_id")
    return GraphPause(
        thread_id=thread_id,
        interrupt_id=signal.id,
        checkpoint=cast(dict[str, JsonValue], saved.checkpoint),
        metadata=cast(dict[str, JsonValue], saved.metadata),
        parent_id=parent_id,
        task_id=task_id,
        prompt=signal.value,
    )


def restore_pause(saver: InMemorySaver, thread_id: UUID, pause: GraphPause) -> None:
    if pause.thread_id != thread_id:
        raise DialogueResumeError(
            "Graph checkpoint belongs to a different conversation"
        )
    checkpoint = cast(Checkpoint, pause.checkpoint)
    try:
        restored = saver.put(
            graph_config(thread_id, pause.parent_id),
            checkpoint,
            cast(CheckpointMetadata, pause.metadata),
            checkpoint["channel_versions"],
        )
        saver.put_writes(
            restored,
            [
                (
                    INTERRUPT_CHANNEL,
                    [Interrupt(value=pause.prompt, id=pause.interrupt_id)],
                )
            ],
            pause.task_id,
        )
    except (KeyError, ValueError, TypeError):
        raise DialogueResumeError("Invalid graph checkpoint") from None
