import pytest

from healthassist.messages import RequestIdConflict, replay_reply


def test_replay_returns_the_original_reply_for_identical_input() -> None:
    assert replay_reply("合成演示消息", "合成演示消息", "首次回复") == "首次回复"


def test_request_id_cannot_be_reused_for_a_different_message() -> None:
    with pytest.raises(RequestIdConflict):
        replay_reply("另一条消息", "合成演示消息", "首次回复")
