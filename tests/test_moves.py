# Replace the heavy sic_framework device-based agent with a simple mock agent for tests
from unittest.mock import Mock, AsyncMock

import pytest

from nardial.mini_dialogs import MiniDialog
from nardial.moves import MoveSay, MOVE_SAY_OPTIONS, MOVE_ASK_OPEN


def mock_agent():
    # Build a minimal agent with the same interface used by MiniDialog but mocked behaviors
    agent = Mock()
    agent.say = AsyncMock()
    agent.ask_yesno = AsyncMock(return_value='no')
    agent.ask_open = AsyncMock(return_value='answer')
    agent.ask_options = AsyncMock(return_value='dreaming')
    agent.play_audio_async = AsyncMock()
    agent.play_motion_sequence = Mock()
    agent.play_animation = Mock()
    agent.personalize = Mock(return_value=None)
    return agent


@pytest.mark.parametrize("move, method, argument", [
    ({"type": "say", "text": "Hello"}, "say", "Hello"),
    (MoveSay(text="Hello"), "say", "Hello"),  # moves can also be objects
    ({"type": "play", "audio": "bell.wav"}, "play_audio_async", "bell.wav"),
    ({"type": "motion_sequence", "motion_sequence": "wave"}, "play_motion_sequence", "wave"),
    ({"type": "animation", "animation_name": "No_1"}, "play_animation", "No_1"),
])
async def test_move_reaches_the_agent(move, method, argument):
    agent = mock_agent()
    await MiniDialog(dialog_id="1", moves=[move]).run(agent=agent)

    [call] = getattr(agent, method).call_args_list
    assert call.args == (argument,)


@pytest.mark.parametrize("move, stored", [
    ({"type": "ask_yesno"}, "no"),
    ({"type": "ask_open"}, "answer"),
    ({"type": "ask_options", "options": ["dreaming", "sleeping"]}, "dreaming"),
])
async def test_answer_is_stored_in_the_variable(move, stored):
    dialog = MiniDialog(dialog_id="1", moves=[{**move, "text": "Q?", "set_variable": "x"}])
    await dialog.run(agent=mock_agent())

    assert dialog.user_model["x"] == stored


async def test_answer_is_added_to_the_interests_once():
    move = {"type": "ask_open", "text": "Q?", "add_interest_from_answer": True}
    topics = ["music"]
    await MiniDialog(dialog_id="1", moves=[move, move]).run(agent=mock_agent(), topics_of_interest=topics)

    assert topics == ["music", "answer"]


@pytest.mark.asyncio
async def test_move_say_options(monkeypatch):
    monkeypatch.setattr("nardial.mini_dialogs.random.choice", lambda seq: seq[1])
    moves = [
        {
            "type": MOVE_SAY_OPTIONS,
            "options": ["Testing Move Say...", "Testing Move Say Again..."],
        }
    ]
    dialog = MiniDialog(dialog_id="1", moves=moves)
    agent = mock_agent()
    await dialog.run(agent=agent)

    agent.say.assert_called_once_with("Testing Move Say Again...", voice_settings=None)


@pytest.mark.asyncio
async def test_move_ask_open_stores_nlu_entity():
    from nardial.providers.nlu import NLUResult
    agent = mock_agent()
    agent.ask_open = AsyncMock(return_value="een hamster")
    agent.last_nlu_result = NLUResult(transcript="een hamster", intent="animals",
                                      parameters={"dier": "hamster"})
    moves = [{"type": MOVE_ASK_OPEN, "text": "Welk huisdier?", "context": "animals",
              "set_variable": "huisdier"}]
    dialog = MiniDialog(dialog_id="1", moves=moves)
    await dialog.run(agent=agent)
    assert dialog.user_model["huisdier"] == "hamster"


@pytest.mark.asyncio
async def test_move_ask_open_without_entity_stores_answer():
    from nardial.providers.nlu import NLUResult
    agent = mock_agent()
    agent.ask_open = AsyncMock(return_value="een hamster")
    agent.last_nlu_result = NLUResult(transcript="een hamster", intent="animals")
    moves = [{"type": MOVE_ASK_OPEN, "text": "Welk huisdier?", "set_variable": "huisdier"}]
    dialog = MiniDialog(dialog_id="1", moves=moves)
    await dialog.run(agent=agent)
    assert dialog.user_model["huisdier"] == "hamster"
