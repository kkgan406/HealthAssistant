from healthassist.dialogue import DialogueState, Severity, run_dialogue, update_slots


def test_update_slots_uses_newly_reported_duration_without_repeating_symptoms() -> None:
    initial = update_slots(DialogueState(), "头疼两天")
    assert (initial.symptom, initial.duration, initial.severity) == (
        "头痛",
        "两天",
        Severity.UNKNOWN,
    )
    corrected = update_slots(initial, "不是两天，是三天")
    assert (corrected.symptom, corrected.duration) == ("头痛", "三天")
    denied = update_slots(corrected, "不是三天")
    assert denied.duration is None


def test_explicit_denial_differs_from_unknown_and_topic_change_resets_state() -> None:
    previous = DialogueState(symptom="头痛", duration="两天")
    state = update_slots(previous, "不严重")
    assert state.severity is Severity.DENIED
    assert update_slots(state, "帮我查订单") == DialogueState()


def test_uncertain_answers_do_not_become_confirmed_or_denied_slots() -> None:
    previous = DialogueState(symptom="头痛", duration="两天")
    state = update_slots(previous, "不是两天，可能三天，也不确定严不严重")
    assert state.duration is None
    assert state.severity is Severity.UNKNOWN


def test_corrected_symptom_starts_new_context_without_old_order_task() -> None:
    pending = run_dialogue(DialogueState(), "嗓子疼，上次买的药还能吃吗？")
    assert pending.checkpoint.state.pending_compound is not None
    corrected = run_dialogue(pending.checkpoint.state, "不是嗓子疼两天，是咳嗽")
    assert corrected.checkpoint.state.symptom == "咳嗽"
    assert corrected.checkpoint.state.pending_compound is None
    assert corrected.dispatch is None
    assert corrected.checkpoint.missing_slots == ["duration", "severity"]
