"""Tests for the continuous, timestamped session log in participants/<id>.json."""
import json
import re
from unittest.mock import AsyncMock, Mock

import pytest

from nardial.controls import SessionControl
from nardial.conversation_agent import ConversationAgent
from nardial.conversation_state import ConversationState, session_completed
from nardial.interaction_orchestrator import InteractionConfig
from nardial.mini_dialogs import MiniDialog
from nardial.providers.nlu import NLUResult, INTENT_YESNO_YES
from nardial.session_log import SessionHistory, nlu_attempt
from nardial.session_manager import SessionManager

TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


# --- SessionHistory -----------------------------------------------------------

def test_session_history_timestamps_events_and_passes_them_on():
    seen = []
    history = SessionHistory(on_append=seen.append)
    history.append({"role": "robot", "type": "say", "text": "Hi"})

    assert TIMESTAMP.match(history[0]["timestamp"])
    assert list(history[0]) == ["timestamp", "role", "type", "text"]  # timestamp first, for readability
    assert seen == [history[0]]


def test_session_history_keeps_a_given_timestamp():
    history = SessionHistory()
    history.append({"timestamp": "2026-05-06 15:47:04", "role": "user", "type": "answer_open"})
    assert history[0]["timestamp"] == "2026-05-06 15:47:04"


def test_session_history_does_not_stop_the_interaction_when_saving_fails():
    def broken(_event):
        raise OSError("disk full")

    history = SessionHistory(on_append=broken)
    history.append({"role": "robot", "type": "say", "text": "Hi"})
    assert len(history) == 1


# --- ConversationState.record_event -------------------------------------------

def test_record_event_saves_straight_away_with_session_still_open(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    sid = state.start_session(participant_id="p1")
    state.record_event(sid, {"timestamp": "2026-05-06 15:47:04", "role": "robot", "type": "say", "text": "Hi"})

    data = json.loads((tmp_path / "participants" / "p1.json").read_text(encoding="utf-8"))
    session = data["sessions"][0]
    assert "ended_at" not in session
    assert TIMESTAMP.match(session["started_at"])
    assert session["events"] == [{"timestamp": "2026-05-06 15:47:04", "role": "robot", "type": "say", "text": "Hi"}]


# --- ConversationAgent attempts -----------------------------------------------

@pytest.fixture
def real_agent(monkeypatch):
    orch = Mock()
    orch.say = AsyncMock()
    orch.listen = AsyncMock()
    orch.interaction_conf = InteractionConfig()
    monkeypatch.setattr("nardial.conversation_agent.InteractionOrchestrator", Mock(return_value=orch))
    return ConversationAgent(device=Mock(), tts_provider=Mock(), nlu_provider=Mock())


@pytest.mark.asyncio
async def test_ask_yesno_keeps_every_attempt(real_agent):
    real_agent.orchestrator.listen.side_effect = [
        NLUResult(transcript="hmm"),
        NLUResult(transcript="yeah sure", intent=INTENT_YESNO_YES),
    ]
    assert await real_agent.ask_yesno("Shall we?", max_attempts=2) == "yes"

    assert [(a["text"], a["intent"]) for a in real_agent.last_attempts] == [
        ("hmm", None), ("yeah sure", INTENT_YESNO_YES)]
    assert all(TIMESTAMP.match(a["timestamp"]) for a in real_agent.last_attempts)
    assert real_agent.last_nlu_result.transcript == "yeah sure"


@pytest.mark.asyncio
async def test_each_ask_starts_with_a_fresh_attempt_list(real_agent):
    real_agent.orchestrator.listen.return_value = NLUResult(transcript="pizza", intent="food")
    await real_agent.ask_open("Favourite food?")
    await real_agent.ask_open("And drink?")
    assert len(real_agent.last_attempts) == 1


# --- Move recording -------------------------------------------------------------

def _dialog_with_agent(**agent_attrs):
    agent = Mock()
    agent.say = AsyncMock()
    for name, value in agent_attrs.items():
        setattr(agent, name, value)
    md = MiniDialog("d", moves=[])
    md.set_conversation_config(agent, [], [], {})
    return md, agent


@pytest.mark.asyncio
async def test_yesno_records_question_before_listening_and_answer_with_nlu_data():
    attempts = [{"timestamp": "2026-05-06 15:47:04", "text": "hmm", "intent": None},
                {"timestamp": "2026-05-06 15:47:08", "text": "yeah sure", "intent": "answer_yes"}]
    md, agent = _dialog_with_agent(last_nlu_result=NLUResult(transcript="yeah sure", intent="answer_yes"),
                                   last_attempts=attempts)

    async def ask_yesno(*_a, **_k):
        # The question is already in the log while the robot is listening.
        assert md.session_history[-1]["type"] == "ask_yesno"
        return "yes"

    agent.ask_yesno = ask_yesno
    await md.handle_move_ask_yesno({"type": "ask_yesno", "text": "Shall we do another one?"})

    question, answer = md.session_history
    assert question["role"] == "robot" and question["question"] == "Shall we do another one?"
    assert "text" not in question
    assert answer == {
        "timestamp": "2026-05-06 15:47:08", "role": "user", "type": "answer_yesno",
        "text": "yeah sure", "intent": "answer_yes", "entity": None,
        "interrupted": False, "attempts": attempts,
    }


@pytest.mark.asyncio
async def test_single_attempt_answer_has_no_attempts_list():
    md, agent = _dialog_with_agent(
        last_nlu_result=NLUResult(transcript="a dog", intent="animal", parameters={"animal": "dog"}),
        last_attempts=[{"timestamp": "2026-05-06 15:47:04", "text": "a dog", "intent": "animal"}],
    )
    agent.ask_open = AsyncMock(return_value="a dog")
    await md.handle_move_ask_open({"type": "ask_open", "text": "Favourite animal?"})

    answer = md.session_history[-1]
    assert "attempts" not in answer
    assert answer["text"] == "a dog"
    assert answer["entity"] == "dog"


@pytest.mark.asyncio
async def test_open_answer_logs_the_llm_extracted_entity():
    md, agent = _dialog_with_agent(
        last_nlu_result=NLUResult(transcript="my favourite animal is a zebra", intent="open"),
        last_attempts=[nlu_attempt(NLUResult(transcript="my favourite animal is a zebra"))],
    )
    agent.ask_open = AsyncMock(return_value="my favourite animal is a zebra")
    agent.ask_llm = AsyncMock(return_value="zebra")
    await md.handle_move_ask_open({"type": "ask_open", "text": "Favourite animal?",
                                   "set_variable": "animal", "llm_extract_entity": True})

    answer = md.session_history[-1]
    assert answer["text"] == "my favourite animal is a zebra"
    assert answer["entity"] == "zebra"
    assert md.user_model["animal"] == "zebra"


# --- End to end: stopping mid-session -------------------------------------------

class StopInteraction(BaseException):
    """Stands in for Ctrl+C or killing the program mid-session."""


def test_log_is_complete_up_to_an_interruption(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialogs = [
        {"id": "greeting_1", "type": "functional", "functional_type": "greeting",
         "moves": [{"type": "say", "text": "Hello!"}, {"type": "say", "text": "How are you?"}]},
    ]
    path = tmp_path / "dialogs.json"
    path.write_text(json.dumps(dialogs), encoding="utf-8")

    agent = make_mock_agent()
    agent.say = AsyncMock(side_effect=[None, StopInteraction()])
    manager = SessionManager(session_agenda=["greeting_1"], agent=agent, dialog_json_path=str(path),
                             participant_id="p_stop")
    with pytest.raises(StopInteraction):
        manager.run()

    data = json.loads((tmp_path / "participants" / "p_stop.json").read_text(encoding="utf-8"))
    session = data["sessions"][0]
    assert "ended_at" not in session
    assert not session_completed(session)  # so resume=True can pick it up
    assert [(e["type"], e.get("text") or e.get("dialog_id")) for e in session["events"]] == [
        ("dialog_start", "greeting_1"), ("say", "Hello!"), ("say", "How are you?"), ("session_end", None)]
    assert all(TIMESTAMP.match(e["timestamp"]) for e in session["events"])
    assert session["events"][-1]["completed"] is False
    assert session["events"][-1]["reason"] == "error: StopInteraction: "


# --- Character, interrupted flag ------------------------------------------------

@pytest.mark.asyncio
async def test_robot_speech_is_logged_with_its_character():
    md, agent = _dialog_with_agent(last_nlu_result=None, last_attempts=[])
    md.characters = {"eddy": {"voice_settings": {"voice_id": "x"}}}
    agent.ask_open = AsyncMock(return_value=None)
    agent.play_audio_async = AsyncMock()

    await md._dispatch_move({"type": "say", "text": "Hello", "character": "eddy"})
    await md._dispatch_move({"type": "say", "text": "Hi"})
    await md._dispatch_move({"type": "ask_open", "text": "Name?", "character": "eddy"})
    await md._dispatch_move({"type": "play", "audio_file": "bell.wav"})

    say_eddy, say_default, question, _answer, audio = md.session_history
    assert say_eddy["character"] == "eddy"
    assert say_default["character"] is None  # default voice
    assert question["character"] == "eddy"
    assert "character" not in audio  # not speech


@pytest.mark.asyncio
async def test_character_inside_a_branch_is_that_of_the_sub_move():
    md, agent = _dialog_with_agent()
    md.characters = {"kata": {"voice_settings": {"voice_id": "k"}}}
    md.current_outcome = "a"
    await md._dispatch_move({"type": "branch", "on": "outcome",
                             "cases": {"a": [{"type": "say", "text": "Yo", "character": "kata"}]}})
    assert md.session_history[-1]["character"] == "kata"


@pytest.mark.asyncio
async def test_interrupted_listen_is_flagged_on_answer_and_attempt(real_agent):
    real_agent.orchestrator.listen.return_value = NLUResult(transcript="I th", interrupted=True)
    md = MiniDialog("d", moves=[])
    md.set_conversation_config(real_agent, [], [], {})
    await md.handle_move_ask_open({"type": "ask_open", "text": "What do you think?"})

    answer = md.session_history[-1]
    assert answer["interrupted"] is True
    assert real_agent.last_attempts[-1]["interrupted"] is True


# --- Pause/skip and session end -------------------------------------------------

def test_control_listeners_hear_pause_resume_and_skip():
    control = SessionControl({"toggle_pause": ["space"], "skip_listen": ["s"]})
    heard = []
    control.add_listener(heard.append)
    control.toggle_pause()
    control.toggle_pause()
    control.skip_listen()
    control.remove_listener(heard.append)
    control.skip_listen()
    assert heard == ["pause", "resume", "skip_listen"]


def _run_greeting(tmp_path, monkeypatch, agent, participant):
    monkeypatch.chdir(tmp_path)
    dialogs = [{"id": "greeting_1", "type": "functional", "functional_type": "greeting",
                "moves": [{"type": "say", "text": "Hello!"}]}]
    path = tmp_path / "dialogs.json"
    path.write_text(json.dumps(dialogs), encoding="utf-8")
    manager = SessionManager(session_agenda=["greeting_1"], agent=agent, dialog_json_path=str(path),
                             participant_id=participant)
    manager.run()
    data = json.loads((tmp_path / "participants" / f"{participant}.json").read_text(encoding="utf-8"))
    return data["sessions"][-1]


def test_pause_and_skip_are_logged_and_session_end_is_completed(tmp_path, monkeypatch, make_mock_agent):
    agent = make_mock_agent()
    control = SessionControl({"toggle_pause": ["space"], "skip_listen": ["s"], "start_paused": True})
    control.resume()  # started by the researcher before the session runs; not part of the log
    agent.orchestrator.control = control
    agent.orchestrator.start_controls = AsyncMock()
    agent.orchestrator.stop_controls = AsyncMock()

    async def say(*_a, **_k):
        control.toggle_pause()
        control.toggle_pause()
        control.skip_listen()

    agent.say = AsyncMock(side_effect=say)
    session = _run_greeting(tmp_path, monkeypatch, agent, "p_ctrl")

    events = [(e["type"], e.get("action")) for e in session["events"]]
    assert events == [("dialog_start", None), ("say", None), ("control", "pause"), ("control", "resume"),
                      ("control", "skip_listen"), ("dialog_end", None), ("session_end", None)]
    assert session["events"][-1]["completed"] is True
    assert session["events"][-1]["reason"] == "completed"
    assert session_completed(session)
    assert "ended_at" not in session


def test_session_that_starts_paused_logs_it(tmp_path, monkeypatch, make_mock_agent):
    agent = make_mock_agent()
    control = SessionControl({"toggle_pause": ["space"], "start_paused": True})
    agent.orchestrator.control = control
    agent.orchestrator.start_controls = AsyncMock()
    agent.orchestrator.stop_controls = AsyncMock()

    # The researcher presses space while the session waits to start.
    original_wait = control.wait_until_running

    async def wait_until_running():
        if control.paused:
            control.toggle_pause()
        await original_wait()

    control.wait_until_running = wait_until_running
    session = _run_greeting(tmp_path, monkeypatch, agent, "p_paused")

    first, second = session["events"][:2]
    assert (first["type"], first["action"], first["start_paused"]) == ("control", "pause", True)
    assert (second["type"], second["action"]) == ("control", "resume")


def test_ctrl_c_is_logged_as_stopped(tmp_path, monkeypatch, make_mock_agent):
    agent = make_mock_agent()
    agent.say = AsyncMock(side_effect=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        _run_greeting(tmp_path, monkeypatch, agent, "p_ctrl_c")

    data = json.loads((tmp_path / "participants" / "p_ctrl_c.json").read_text(encoding="utf-8"))
    session = data["sessions"][-1]
    assert not session_completed(session)
    assert (session["events"][-1]["type"], session["events"][-1]["completed"], session["events"][-1]["reason"]) == \
        ("session_end", False, "stopped")


def test_a_failing_dialog_is_logged_on_its_dialog_end(tmp_path, monkeypatch, make_mock_agent):
    agent = make_mock_agent()
    agent.say = AsyncMock(side_effect=RuntimeError("speaker unplugged"))
    session = _run_greeting(tmp_path, monkeypatch, agent, "p_err")

    dialog_end = next(e for e in session["events"] if e["type"] == "dialog_end")
    assert dialog_end["error"] == "RuntimeError: speaker unplugged"
    assert session["events"][-1]["reason"] == "completed"  # the session itself carried on


# --- Compatibility with code written for earlier nardial versions ---------------

def test_old_style_record_calls_still_work_and_use_the_new_fields():
    """A custom dialog type that records like the built-in handlers of earlier versions did."""
    md, _agent = _dialog_with_agent()
    md._record_robot("ask_open", "What is your name?")
    md._record_user("answer_open", "Sam")
    md._record_robot("say", "Nice to meet you")

    question, answer, say = md.session_history
    assert question["question"] == "What is your name?" and "text" not in question
    assert answer["text"] == "Sam" and answer["role"] == "user"
    assert "intent" not in answer  # no NLU data from an old-style call
    assert say["text"] == "Nice to meet you"
    assert all(TIMESTAMP.match(e["timestamp"]) for e in md.session_history)


@pytest.mark.asyncio
async def test_wrappers_around_record_robot_and_record_user_see_every_question_and_answer(monkeypatch):
    """Code that wraps the old recording methods (like a project's own research logger) keeps seeing
    the built-in handlers' questions and answers, with the same (type, text) arguments as before."""
    seen = []
    original_robot, original_user = MiniDialog._record_robot, MiniDialog._record_user

    def record_robot(self, type_name, text, **extra):
        seen.append(("robot", type_name, text))
        original_robot(self, type_name, text, **extra)

    def record_user(self, type_name, text, **extra):
        seen.append(("user", type_name, text))
        original_user(self, type_name, text, **extra)

    monkeypatch.setattr(MiniDialog, "_record_robot", record_robot)
    monkeypatch.setattr(MiniDialog, "_record_user", record_user)

    md, agent = _dialog_with_agent(
        last_nlu_result=NLUResult(transcript="yeah sure", intent="answer_yes"),
        last_attempts=[{"timestamp": "2026-05-06 15:47:08", "text": "yeah sure", "intent": "answer_yes",
                        "interrupted": False}],
    )
    agent.ask_yesno = AsyncMock(return_value="yes")
    await md._dispatch_move({"type": "say", "text": "Hi"})
    await md._dispatch_move({"type": "ask_yesno", "text": "Ready?"})

    assert seen == [("robot", "say", "Hi"), ("robot", "ask_yesno", "Ready?"), ("user", "answer_yesno", "yeah sure")]
    answer = md.session_history[-1]
    assert (answer["text"], answer["intent"]) == ("yeah sure", "answer_yes")
    assert answer["timestamp"] == "2026-05-06 15:47:08"


def test_answer_without_nlu_data_logs_the_answer_as_text():
    md, _agent = _dialog_with_agent(last_nlu_result=None, last_attempts=[])
    md._record_answer("answer_options", "red")
    assert md.session_history[-1]["text"] == "red"


# --- Ctrl+C under the SIC framework ----------------------------------------------

class SicExit(BaseException):
    """Stands in for SIC's Ctrl+C handler, which ends the process with os._exit()."""


def test_ctrl_c_caught_by_another_handler_still_logs_session_end(tmp_path, monkeypatch, make_mock_agent):
    """SIC replaces Python's Ctrl+C handling and exits the process at once, so the session never sees an
    exception. SessionManager's own handler goes in front of it, logs session_end, then calls it."""
    import signal

    calls = []

    def sic_handler(signum, frame):
        calls.append(signum)
        raise SicExit()

    original = signal.signal(signal.SIGINT, sic_handler)
    try:
        agent = make_mock_agent()
        agent.say = AsyncMock(side_effect=lambda *a, **k: signal.raise_signal(signal.SIGINT))
        with pytest.raises(SicExit):
            _run_greeting(tmp_path, monkeypatch, agent, "p_sic")
        assert signal.getsignal(signal.SIGINT) is sic_handler  # put back after the run
    finally:
        signal.signal(signal.SIGINT, original)

    assert calls == [signal.SIGINT]  # SIC's handler still ran
    data = json.loads((tmp_path / "participants" / "p_sic.json").read_text(encoding="utf-8"))
    ends = [e for e in data["sessions"][-1]["events"] if e["type"] == "session_end"]
    assert [(e["completed"], e["reason"]) for e in ends] == [(False, "stopped")]  # logged once


def test_saving_leaves_no_temporary_files(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    sid = state.start_session(participant_id="p1")
    for i in range(3):
        state.record_event(sid, {"timestamp": "2026-05-06 15:47:04", "role": "robot", "type": "say", "text": str(i)})
    assert sorted(p.name for p in (tmp_path / "participants").iterdir()) == [".gitignore", "p1.json"]


# --- Making sure Ctrl+C stops the program -------------------------------------------

def _manager_with_history():
    manager = SessionManager.__new__(SessionManager)  # only the stop handling is used here
    manager._session_history = SessionHistory()
    manager._session_end_logged = False
    return manager


def test_hanging_shutdown_is_ended_after_the_grace_period(monkeypatch):
    """SIC's shutdown can hang (stopping the microphone); the program is then ended anyway."""
    import os
    import signal
    import threading
    import time

    exited = threading.Event()
    monkeypatch.setattr(os, "_exit", lambda code: exited.set())

    def hanging_sic_handler(signum, frame):
        time.sleep(1)  # stands in for a shutdown that does not finish

    original = signal.signal(signal.SIGINT, hanging_sic_handler)
    try:
        manager = _manager_with_history()
        monkeypatch.setattr(SessionManager, "STOP_GRACE_SECONDS", 0.1)
        restore = manager._install_stop_handlers()
        try:
            signal.raise_signal(signal.SIGINT)
        finally:
            restore()
    finally:
        signal.signal(signal.SIGINT, original)

    assert exited.is_set()
    assert manager._session_history[-1]["reason"] == "stopped"


def test_second_ctrl_c_ends_the_program_at_once(monkeypatch):
    import os
    import signal

    exits = []

    class Exited(BaseException):
        pass

    def fake_exit(code):
        exits.append(code)
        raise Exited()

    monkeypatch.setattr(os, "_exit", fake_exit)
    ignored = []
    original = signal.signal(signal.SIGINT, lambda signum, frame: ignored.append(signum))  # SIC: ignores repeats
    try:
        manager = _manager_with_history()
        monkeypatch.setattr(SessionManager, "STOP_GRACE_SECONDS", 60)
        restore = manager._install_stop_handlers()
        try:
            signal.raise_signal(signal.SIGINT)  # first: logs and hands over to SIC
            with pytest.raises(Exited):
                signal.raise_signal(signal.SIGINT)  # second: ends the program
        finally:
            restore()
    finally:
        signal.signal(signal.SIGINT, original)

    assert exits == [1]
    assert len([e for e in manager._session_history if e["type"] == "session_end"]) == 1


def test_watchdog_is_cancelled_when_the_program_stops_in_time(monkeypatch):
    import os
    import signal
    import time

    exits = []
    monkeypatch.setattr(os, "_exit", exits.append)
    manager = _manager_with_history()
    monkeypatch.setattr(SessionManager, "STOP_GRACE_SECONDS", 0.1)
    restore = manager._install_stop_handlers()
    try:
        with pytest.raises(KeyboardInterrupt):  # Python's default handling: unwinds normally
            signal.raise_signal(signal.SIGINT)
    finally:
        restore()
    time.sleep(0.3)
    assert exits == []


# --- Completion without ended_at ---------------------------------------------------

def test_completion_comes_from_session_end_and_old_files_still_count(tmp_path):
    assert session_completed({"events": [{"type": "session_end", "completed": True}]})
    assert not session_completed({"events": [{"type": "session_end", "completed": False, "reason": "stopped"}]})
    assert not session_completed({"events": [{"type": "say", "text": "Hi"}]})  # killed: no session_end
    assert session_completed({"ended_at": "2026-08-12T10:13:43.893845+00:00", "events": []})  # earlier version


def test_end_session_called_directly_adds_session_end(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    sid = state.start_session(participant_id="p1")
    state.end_session(sid, completed_ids=["d"])
    state.end_session(sid, completed_ids=["d"])  # no second session_end

    data = json.loads((tmp_path / "participants" / "p1.json").read_text(encoding="utf-8"))
    session = data["sessions"][0]
    assert [e["type"] for e in session["events"]] == ["session_end"]
    assert session_completed(session) and "ended_at" not in session
    assert state.count_completed_sessions() == 1


def test_stopped_session_is_resumable(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    sid = state.start_session(participant_id="p1")
    state.record_event(sid, {"timestamp": "2026-05-06 15:47:04", "role": "system", "type": "session_end",
                             "completed": False, "reason": "stopped"})
    fresh = ConversationState(base_dir=str(tmp_path), participant_id="p1")
    assert fresh.find_incomplete_session().session_id == sid
    assert fresh.count_completed_sessions() == 0
