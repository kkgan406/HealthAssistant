from uuid import uuid4

import pytest

from healthassist.dialogue import DialogueCheckpoint, DialogueState, run_dialogue
from healthassist.dialogue_checkpoint import DialogueResumeError


def test_langgraph_restores_waiting_node_from_serialized_checkpoint() -> None:
    thread_id = uuid4()
    paused = run_dialogue(DialogueState(), "头疼", thread_id=thread_id)
    archive = DialogueCheckpoint.model_validate_json(
        paused.checkpoint.model_dump_json()
    ).graph_pause
    assert archive is not None
    assert archive.thread_id == thread_id
    assert archive.interrupt_id

    # The saved graph, rather than the fallback state, supplies the symptom.
    next_turn = run_dialogue(
        DialogueState(), "两天", thread_id=thread_id, resume=archive
    )
    assert next_turn.checkpoint.state.symptom == "头痛"
    assert next_turn.checkpoint.missing_slots == ["severity"]
    followup = next_turn.checkpoint.graph_pause
    assert followup is not None and followup.interrupt_id != archive.interrupt_id
    completed = run_dialogue(
        DialogueState(), "轻微", thread_id=thread_id, resume=followup
    )
    assert completed.checkpoint.graph_pause is None
    assert completed.checkpoint.missing_slots == []
    assert "两天" in completed.message


def test_graph_pause_cannot_be_restored_into_another_conversation() -> None:
    paused = run_dialogue(DialogueState(), "头疼", thread_id=uuid4())
    assert paused.checkpoint.graph_pause is not None
    with pytest.raises(DialogueResumeError):
        run_dialogue(
            DialogueState(),
            "两天",
            thread_id=uuid4(),
            resume=paused.checkpoint.graph_pause,
        )
