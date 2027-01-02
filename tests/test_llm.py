import pytest

from nardial.authoring.factory import DialogFactory
from nardial.interaction_orchestrator import InteractionConfig
from nardial.mini_dialogs import CONVERSATION_START_MESSAGE, NO_ANSWER_MESSAGE, MiniDialog, LLMDialog
from nardial.moves import MOVE_ASK_LLM, MOVE_ANSWER_LLM, MOVE_LLM_FOLLOWUP
from nardial.providers.nlu import NLUResult


@pytest.mark.asyncio
async def test_run_llm_exchange_happy_path(session_history, user_model, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(
        ask_llm_side_effect=["LLM Q1", "LLM Q2"],
        ask_open_side_effect=["My favorite is 'pizza'", "I like cats"]
    )

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md._run_llm_exchange(prompt="p", max_turns=2, set_variable='favorite')

    assert agent.ask_llm.call_count == 2
    assert agent.orchestrator.listen.call_count == 2

    types = [entry['type'] for entry in session_history]
    assert MOVE_ASK_LLM in types
    assert MOVE_ANSWER_LLM in types

    assert user_model['favorite'] == 'cats'


@pytest.mark.asyncio
async def test_run_llm_exchange_quit_phrase_stops_early(session_history, user_model, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(
        ask_llm_side_effect=["LLM Q1", "LLM Q2"],
        ask_open_side_effect=["stop please"]
    )

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md._run_llm_exchange(prompt="p", max_turns=3, set_variable=None, quit_phrases=["stop"])

    assert agent.ask_llm.call_count == 1
    assert agent.orchestrator.listen.call_count == 1


@pytest.mark.asyncio
async def test_run_llm_exchange_quit_signal(session_history, user_model, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(
        ask_llm_side_effect=["finished <<QUIT>>"],
        ask_open_side_effect=[]
    )

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md._run_llm_exchange(prompt="p", max_turns=3, set_variable=None, quit_phrases=None, quit_signal="<<QUIT>>")

    assert agent.ask_llm.call_count == 1
    agent.say.assert_called_once()
    say_arg = agent.say.call_args[0][0]
    assert "<<QUIT>>" not in say_arg
    assert "finished" in say_arg


@pytest.mark.asyncio
async def test_handle_move_ask_llm_calls_run(session_history, user_model, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(
        ask_llm_side_effect=["LLM Q1"],
        ask_open_side_effect=["ans"]
    )

    move = {'prompt': 'hello', 'max_turns': 1, 'set_variable': 'fav', 'quit_phrases': None, 'quit_signal': None}

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_llm(move)

    assert agent.ask_llm.call_count == 1
    assert agent.orchestrator.listen.call_count == 1
    assert user_model['fav'] == 'ans'
    assert any(entry['type'] == MOVE_ASK_LLM for entry in session_history)
    assert any(entry['type'] == MOVE_ANSWER_LLM for entry in session_history)


@pytest.mark.asyncio
async def test_llm_dialog_run_respects_max_turns(session_history, user_model, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(
        ask_llm_side_effect=["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"],
        ask_open_side_effect=["a1", "a2", "a3", "a4", "a5"]
    )

    dialog = LLMDialog('d1', moves=[], prompt='p', max_turns=3)
    dialog.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await dialog.run(agent, session_history, topics_of_interest, user_model)

    assert agent.ask_llm.call_count == 3
    assert agent.orchestrator.listen.call_count == 3


@pytest.mark.asyncio
async def test_ask_open_llm_followup_generates_response(
        session_history, user_model, topics_of_interest, make_mock_agent):
    """llm_followup on ask_open: after the user replies, the LLM generates a contextual followup."""
    agent = make_mock_agent(
        ask_open_side_effect=["I love hiking in the mountains."],
        ask_llm_side_effect=["That sounds wonderful! Mountains are so peaceful."],
    )

    move = {
        'type': 'ask_open',
        'text': 'What did you do this weekend?',
        'set_variable': 'weekend_activity',
        'llm_followup': 'You are a friendly robot. Respond warmly to what the user just said.',
    }

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_open(move)

    # LLM should have been called once with the user's answer as the prompt
    agent.ask_llm.assert_called_once()
    call_kwargs = agent.ask_llm.call_args.kwargs
    assert call_kwargs['user_prompt'] == "I love hiking in the mountains."
    assert 'friendly robot' in call_kwargs['system_prompt']

    # The LLM response should be spoken and recorded
    agent.say.assert_called_once_with(
        "That sounds wonderful! Mountains are so peaceful.",
        voice_settings=None
    )
    assert any(entry['type'] == MOVE_LLM_FOLLOWUP for entry in session_history)

    # User's answer is still stored via set_variable (extract_open_value picks the last token)
    assert user_model.get('weekend_activity') == 'mountains'


@pytest.mark.asyncio
async def test_llm_followup_gets_variables_and_who_said_what(
        session_history, user_model, topics_of_interest, make_mock_agent):
    """The LLM sees the conversation with the right speakers, and the last answer only once."""
    agent = make_mock_agent(
        ask_open_side_effect=["Pizza!"],
        ask_llm_side_effect=["Great choice, pizza is delicious!"],
    )

    session_history.extend([
        {"role": "system", "type": "dialog_start", "dialog_id": "d"},
        {"role": "robot", "type": "say", "text": "Let's talk about food."},
        {"role": "robot", "type": "animation", "text": "Played animation. "},
        {"role": "robot", "type": "ask_yesno", "question": "Are you hungry?"},
        {"role": "user", "type": "answer_yesno", "text": None},
        {"role": "system", "type": "timed_wait", "text": "Waited 2 seconds"},
        {"role": "system", "type": "wait_for_web_input", "text": "Received web input: lunch", "value": "lunch"},
        {"role": "robot", "type": "custom_speech", "text": "Lunch it is."},
    ])
    user_model["name"] = "Sam"

    move = {
        'type': 'ask_open',
        'text': 'What is your favorite food?',
        'set_variable': 'food',
        'llm_followup': 'Tell %name% something nice about %food%.',
    }

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_open(move)

    call_kwargs = agent.ask_llm.call_args.kwargs
    assert call_kwargs['system_prompt'] == "Tell Sam something nice about Pizza."
    assert [(msg.role, msg.content) for msg in call_kwargs['context_messages']] == [
        ("user", CONVERSATION_START_MESSAGE),
        ("assistant", "Let's talk about food."),
        ("assistant", "Are you hungry?"),
        ("user", NO_ANSWER_MESSAGE),
        ("user", "lunch"),
        ("assistant", "Lunch it is."),
        ("assistant", "What is your favorite food?"),
    ]
    assert call_kwargs['user_prompt'] == "Pizza!"


@pytest.mark.asyncio
@pytest.mark.parametrize("move, answer, heard, expected", [
    ({"type": "ask_yesno"}, "yes", "yeah sure", "yeah sure"),
    ({"type": "ask_yesno"}, "yes", "", "yes"),  # recognised without words
    ({"type": "ask_open"}, None, "", NO_ANSWER_MESSAGE),
    # The LLM finds no entity, but the participant did say something
    ({"type": "ask_open", "llm_extract_entity": True}, "no idea", "no idea", "no idea"),
])
async def test_llm_followup_gets_the_words_that_were_heard(
        session_history, user_model, topics_of_interest, make_mock_agent, move, answer, heard, expected):
    agent = make_mock_agent(ask_open_side_effect=[answer], ask_yes_no_side_effect=[answer],
                            ask_llm_side_effect=["none", "Okay!"])
    agent.last_nlu_result = NLUResult(transcript=heard, intent=None)
    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md._dispatch_move({"text": "Q?", "llm_followup": "p", **move})

    call_kwargs = agent.ask_llm.call_args.kwargs
    assert call_kwargs['user_prompt'] == expected
    assert [msg.content for msg in call_kwargs['context_messages']] == [CONVERSATION_START_MESSAGE, "Q?"]


@pytest.mark.asyncio
async def test_ask_yesno_llm_followup_generates_response(
        session_history, user_model, topics_of_interest, make_mock_agent):
    """llm_followup on ask_yesno: after the user replies yes/no, LLM generates a contextual followup."""
    agent = make_mock_agent(
        ask_yes_no_side_effect=["yes"],
        ask_llm_side_effect=["That's great, dogs are amazing companions!"],
    )

    move = {
        'type': 'ask_yesno',
        'text': 'Do you like dogs?',
        'llm_followup': 'React warmly to the user answer about dogs.',
    }

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_yesno(move)

    agent.ask_llm.assert_called_once()
    call_kwargs = agent.ask_llm.call_args.kwargs
    assert call_kwargs['user_prompt'] == "yes"
    agent.say.assert_called_once_with(
        "That's great, dogs are amazing companions!",
        voice_settings=None
    )
    assert any(entry['type'] == MOVE_LLM_FOLLOWUP for entry in session_history)


@pytest.mark.asyncio
async def test_ask_options_llm_followup_generates_response(
        session_history, user_model, topics_of_interest, make_mock_agent):
    """llm_followup on ask_options: after the user picks an option, LLM generates a contextual followup."""
    agent = make_mock_agent(
        ask_options_side_effect=["forest"],
        ask_llm_side_effect=["Forests are so serene and full of life!"],
    )

    move = {
        'type': 'ask_options',
        'text': 'Which place in nature do you prefer?',
        'options': ['sea', 'forest', 'mountains'],
        'llm_followup': 'Share enthusiasm about the user chosen nature spot.',
    }

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_options(move)

    agent.ask_llm.assert_called_once()
    call_kwargs = agent.ask_llm.call_args.kwargs
    assert call_kwargs['user_prompt'] == "forest"
    agent.say.assert_called_once_with(
        "Forests are so serene and full of life!",
        voice_settings=None
    )
    assert any(entry['type'] == MOVE_LLM_FOLLOWUP for entry in session_history)


@pytest.mark.asyncio
async def test_ask_open_without_llm_followup_does_not_call_llm(
        session_history, user_model, topics_of_interest, make_mock_agent):
    """Without llm_followup, ask_open does not call the LLM."""
    agent = make_mock_agent(ask_open_side_effect=["I like cats."])

    move = {
        'type': 'ask_open',
        'text': 'What is your favorite animal?',
        'set_variable': 'favorite_animal',
    }

    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, user_model)

    await md.handle_move_ask_open(move)

    agent.ask_llm.assert_not_called()
    assert not any(entry['type'] == MOVE_LLM_FOLLOWUP for entry in session_history)


def _dialog_with_fallbacks(agent, session_history, topics_of_interest, **config):
    agent.orchestrator.interaction_conf = InteractionConfig(**config)
    md = MiniDialog('test', moves=[])
    md.set_conversation_config(agent, session_history, topics_of_interest, {"name": "Sam"})
    return md


def _said(agent):
    return [call.args[0] for call in agent.say.call_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("answers, max_turns, fallbacks, expected", [
    # Without a text for the turn, the LLM is asked again once
    ([None], 5, {}, ["Sorry Sam!"]),
    ([None], 1, {}, ["Sorry Sam!"]),
    ([None, "Hi", "Bye <<QUIT>>"], 5, {}, ["Hi", "Bye"]),
    # The dialog's own texts, each at its own moment
    ([None], 5, {"llm_opening_fallback": "Hello %name%", "llm_failure_text": "Oh no"}, ["Hello Sam", "Oh no"]),
    (["Hi", None, "Bye <<QUIT>>"], 5, {"llm_turn_fallback": "Go on"}, ["Hi", "Go on", "Bye"]),
    (["Hi", None], 5, {"llm_turn_fallback": ["Go on"], "llm_failure_text": ""}, ["Hi", "Go on"]),
    # The text took the last turn, so nothing is missing
    (["Hi", None], 2, {"llm_turn_fallback": "Go on"}, ["Hi", "Go on"]),
])
async def test_llm_exchange_when_the_llm_fails(
        session_history, topics_of_interest, make_mock_agent, answers, max_turns, fallbacks, expected):
    agent = make_mock_agent(ask_llm_side_effect=answers, ask_open_side_effect=["ok"])
    md = _dialog_with_fallbacks(agent, session_history, topics_of_interest, llm_failure_text="Sorry %name%!")

    await md._run_llm_exchange(prompt="p", max_turns=max_turns, quit_signal="<<QUIT>>", llm_fallbacks=fallbacks)

    assert _said(agent) == expected


@pytest.mark.asyncio
async def test_llm_followup_fallback_of_the_move_goes_before_the_general_ones(
        session_history, topics_of_interest, make_mock_agent):
    agent = make_mock_agent(ask_llm_side_effect=[None], ask_open_side_effect=["ok"])
    md = _dialog_with_fallbacks(agent, session_history, topics_of_interest, llm_followup_fallback=["A", "B"])
    move = {"type": "ask_open", "text": "Q?", "llm_followup": "p"}

    await md.handle_move_ask_open(move)
    await md.handle_move_ask_open(move)
    await md.handle_move_ask_open({**move, "llm_followup_fallback": "Specific"})
    await md.handle_move_ask_open({**move, "llm_followup_fallback": ""})

    assert sorted(_said(agent)[:2]) == ["A", "B"]
    assert _said(agent)[2:] == ["Specific"]
    assert [e["fallback"] for e in session_history if e["type"] == MOVE_LLM_FOLLOWUP] == [True] * 3


def test_llm_fallbacks_in_dialog_json():
    doc = {"id": "d", "type": "llm_based", "prompt": "p", "llm_turn_fallback": ["a", "b"], "llm_failure_text": "c",
           "moves": [{"type": "ask_yesno", "text": "Q?", "llm_followup_fallback": "d"}]}
    saved = DialogFactory.to_json(DialogFactory.from_json(doc))
    assert {name: saved[name] for name in doc} == doc

    doc["llm_turn_fallback"] = 1
    doc["moves"][0]["llm_followup_fallback"] = [1]
    assert len(DialogFactory.validate_doc(doc)) == 2
