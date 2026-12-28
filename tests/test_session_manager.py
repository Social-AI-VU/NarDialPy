import json
from unittest.mock import AsyncMock, Mock

import pytest

from nardial.agenda.session_plan import SessionPlan, SessionTemplate
from nardial.controls import SessionControl
from nardial.conversation_state import ConversationState, session_completed
from nardial.session_manager import SessionManager
from nardial.user_model import UserModel

GREETING_DOC = {
    "id": "greeting_1",
    "type": "functional",
    "functional_type": "greeting",
    "moves": [{"type": "say", "text": "Hello!"}],
}
FAREWELL_DOC = {
    "id": "farewell_1",
    "type": "functional",
    "functional_type": "farewell",
    "moves": [{"type": "say", "text": "Bye!"}],
}
NARRATIVE_STEP1_DOC = {
    "id": "step_1",
    "type": "narrative",
    "thread": "thread_a",
    "position": 1,
    "moves": [{"type": "say", "text": "Step 1"}],
}
NARRATIVE_STEP2_DOC = {
    "id": "step_2",
    "type": "narrative",
    "thread": "thread_a",
    "position": 2,
    "moves": [{"type": "say", "text": "Step 2"}],
}
CHITCHAT_DOC = {
    "id": "chitchat_1",
    "type": "chitchat",
    "topics": ["pizza"],
    "moves": [{"type": "say", "text": "Pizza chat"}],
}


def write_dialog_json(tmp_path, docs, filename="dialogs.json"):
    path = tmp_path / filename
    path.write_text(json.dumps(docs), encoding="utf-8")
    return str(path)


def say_texts(agent):
    return [call.args[0] for call in agent.say.call_args_list]


def test_plain_string_agenda_runs_dialogs_in_order(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, FAREWELL_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1", "farewell_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_plain_agenda",
    )
    manager.run()

    assert say_texts(agent) == ["Hello!", "Bye!"]
    assert set(manager.conversation_state.completed_dialogs) == {"greeting_1", "farewell_1"}


def test_functional_dialog_can_run_more_than_once_in_a_session(tmp_path, monkeypatch, make_mock_agent):
    """Regression: a functional dialog listed several times on the agenda (e.g. a
    short break between two blocks) used to run only once per session."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, CHITCHAT_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1", "chitchat_1", "greeting_1", "chitchat_1", "greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_repeat_functional",
    )
    manager.run()

    # The functional greeting repeats; the chitchat (ExcludeIfSeenRule) still runs once
    assert say_texts(agent) == ["Hello!", "Pizza chat", "Hello!", "Hello!"]


def test_periodic_insert_runs_a_functional_dialog_repeatedly(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    step3 = {**NARRATIVE_STEP2_DOC, "id": "step_3", "position": 3, "moves": [{"type": "say", "text": "Step 3"}]}
    interlude = {"id": "interlude", "type": "functional", "functional_type": "interlude",
               "moves": [{"type": "say", "text": "Short break!"}]}
    dialog_path = write_dialog_json(tmp_path, [NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, step3, interlude])
    agent = make_mock_agent()
    # Every dialog says one line; let each line take 10 s on a fake clock
    clock = [0.0]
    monkeypatch.setattr("nardial.agenda.resolver.monotonic", lambda: clock[0])

    def speak(*args, **kwargs):
        clock[0] += 10

    agent.say.side_effect = speak

    manager = SessionManager(
        session_agenda=[{
            "type": "narrative_slot",
            "thread": "thread_a",
            "bounds": {"count_min": 3, "count_max": 3},
            "periodic": {"dialog_id": "interlude", "every_seconds": 20, "first_after": 0},
        }],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_periodic_insert",
    )
    manager.run()

    assert say_texts(agent) == ["Short break!", "Step 1", "Short break!", "Step 2", "Short break!", "Step 3"]


def _insert_session(tmp_path, monkeypatch, make_mock_agent, **manager_kwargs):
    """Three narrative steps plus a functional dialog to insert; returns (manager, agent)."""
    monkeypatch.chdir(tmp_path)
    step3 = {**NARRATIVE_STEP2_DOC, "id": "step_3", "position": 3, "moves": [{"type": "say", "text": "Step 3"}]}
    interlude = {"id": "interlude", "type": "functional", "functional_type": "interlude",
               "moves": [{"type": "say", "text": "Short break!"}]}
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, step3, interlude])
    agent = make_mock_agent()
    manager = SessionManager(agent=agent, dialog_json_path=dialog_path, **manager_kwargs)
    return manager, agent


def test_agenda_wide_inserts_run_across_agenda_items(tmp_path, monkeypatch, make_mock_agent):
    manager, agent = _insert_session(
        tmp_path, monkeypatch, make_mock_agent,
        session_agenda=["greeting_1", {"type": "narrative_slot", "thread": "thread_a",
                                       "bounds": {"count_min": 3, "count_max": 3}}],
        inserts=[{"dialog_id": "interlude", "every_dialogs": 2}],
        participant_id="p_agenda_inserts",
    )
    manager.run()

    # The greeting counts too; after step 3 the agenda is over, so no insert follows it.
    assert say_texts(agent) == ["Hello!", "Step 1", "Short break!", "Step 2", "Step 3"]


def test_session_plan_template_inserts_replace_the_managers_own(tmp_path, monkeypatch, make_mock_agent):
    plan = SessionPlan(plan_id="inserts", sessions=[SessionTemplate(
        session_index=1,
        agenda=[{"type": "narrative_slot", "thread": "thread_a", "bounds": {"count_min": 3, "count_max": 3}}],
        inserts=[{"dialog_id": "interlude", "every_dialogs": 1}],
    )])
    (tmp_path / "plan.json").write_text(json.dumps(plan.to_dict()), encoding="utf-8")
    manager, agent = _insert_session(
        tmp_path, monkeypatch, make_mock_agent,
        session_agenda=["greeting_1"],
        inserts=[{"dialog_id": "greeting_1", "every_dialogs": 1}],  # replaced by the template's
        participant_id="p_plan_inserts",
        session_plan_path=str(tmp_path / "plan.json"),
    )
    manager.run()

    assert say_texts(agent) == ["Step 1", "Short break!", "Step 2", "Short break!", "Step 3"]


def test_session_starts_and_stops_orchestrator_controls(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()
    agent.orchestrator.control = SessionControl({"toggle_pause": ["space"]})
    agent.orchestrator.start_controls = AsyncMock()
    agent.orchestrator.stop_controls = AsyncMock()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_controls",
    )
    manager.run()

    assert say_texts(agent) == ["Hello!"]
    agent.orchestrator.start_controls.assert_awaited_once_with(manager._bus)
    agent.orchestrator.stop_controls.assert_awaited_once()


def test_empty_agenda_runs_all_loaded_dialogs_in_loaded_order(tmp_path, monkeypatch, make_mock_agent):
    """Regression: some demos (e.g. demo_dialog_with_characters_*.py) pass
    session_agenda=[] and rely on it running every loaded dialog."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, FAREWELL_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=[],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_empty_agenda",
    )
    manager.run()

    assert say_texts(agent) == ["Hello!", "Bye!"]


def test_mixed_string_and_dict_agenda_resolves_end_to_end(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(
        tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, CHITCHAT_DOC]
    )
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=[
            "greeting_1",
            {"type": "narrative_slot", "thread": "thread_a"},
            {"type": "chitchat_slot"},
        ],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_mixed_agenda",
    )
    manager.run()

    assert say_texts(agent) == ["Hello!", "Step 1", "Pizza chat"]
    assert set(manager.conversation_state.completed_dialogs) == {"greeting_1", "step_1", "chitchat_1"}


def test_constructor_stores_new_params_without_acting_on_them(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_ctor_stubs",
        session_plan_path="unused_plan.json",
        session_index=3,
        reset_history_from_session=1,
        resume=True,
    )

    assert manager.session_plan_path == "unused_plan.json"
    assert manager.session_index == 3
    assert manager.reset_history_from_session == 1
    assert manager.resume is True


def test_default_new_params_are_inert(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_ctor_defaults",
    )

    assert manager.session_plan_path is None
    assert manager.session_index is None
    assert manager.reset_history_from_session is None
    assert manager.resume is False


def test_current_session_number_does_not_double_count_the_just_started_session(tmp_path, monkeypatch, make_mock_agent):
    """Regression: start_session() already appended the current session before
    _current_session_number() ever runs, so len(sessions) must NOT get +1'd."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_session_number",
    )

    assert manager._current_session_number() == 1

    manager.conversation_state.start_session(participant_id="p_session_number", run_id="run_2")
    manager.conversation_state.start_session(participant_id="p_session_number", run_id="run_3")

    assert manager._current_session_number() == 3


def test_session_plan_path_picks_template_for_current_session_number(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, FAREWELL_DOC])

    plan = SessionPlan(
        plan_id="onboarding",
        sessions=[
            SessionTemplate(session_index=1, agenda=["greeting_1"]),
            SessionTemplate(session_index=2, agenda=["farewell_1"]),
        ],
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan.to_dict()), encoding="utf-8")

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=["farewell_1"],  # would prove the plan was never applied if this ran instead
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_session_plan",
        session_plan_path=str(plan_path),
    )

    assert manager.session_agenda == ["greeting_1"]

    manager.run()

    assert say_texts(agent) == ["Hello!"]


def test_session_plan_path_uses_correct_template_after_simulated_prior_sessions(tmp_path, monkeypatch, make_mock_agent):
    """Off-by-one regression: a naive len(sessions) + 1 would land on the
    wrong exact-match template once a prior session is already recorded."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])

    plan = SessionPlan(
        plan_id="onboarding",
        sessions=[
            SessionTemplate(session_index=1, agenda=["session_1_agenda"]),
            SessionTemplate(session_index=2, agenda=["session_2_agenda"]),
            SessionTemplate(session_index=3, agenda=["session_3_agenda"]),
        ],
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan.to_dict()), encoding="utf-8")

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=[],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_session_plan_offbyone",
        session_plan_path=str(plan_path),
    )
    assert manager.session_agenda == ["session_1_agenda"]  # this session is session_number == 1

    # Simulate that one earlier session for this participant already
    # happened before this SessionManager's session started.
    manager.conversation_state.sessions.insert(0, manager.conversation_state.sessions[0])
    assert manager._current_session_number() == 2

    resolved = manager._resolve_session_plan_agenda()

    assert resolved == ["session_2_agenda"]


def test_session_plan_path_falls_back_to_given_agenda_when_plan_missing(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_session_plan_missing",
        session_plan_path=str(tmp_path / "does_not_exist.json"),
    )

    assert manager.session_agenda == ["greeting_1"]


def _seed_ended_sessions(tmp_path, participant_id, count):
    """`count` ended sessions for `participant_id`, all recorded on one
    ConversationState instance so they actually land on disk together --
    see test_conversation_state.py's _seed_three_sessions for why a fresh
    instance can't be used per session (self.sessions never reloads from
    disk, and save_participant_transcript() only ever writes what's in the
    current instance's self.sessions, so separate instances would each
    clobber the previous one's write instead of accumulating)."""
    state = ConversationState(base_dir=str(tmp_path), participant_id=participant_id)
    for i in range(count):
        sid = state.start_session(participant_id=participant_id, run_id=f"seed_{i}")
        state.end_session(sid, completed_ids=[f"seed_dialog_{i}"])
    return state


def test_session_index_override_picks_template_regardless_of_actual_session_count(
    tmp_path, monkeypatch, make_mock_agent
):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, FAREWELL_DOC])

    plan = SessionPlan(
        plan_id="onboarding",
        sessions=[
            SessionTemplate(session_index=1, agenda=["greeting_1"]),
            SessionTemplate(session_index=2, agenda=["farewell_1"]),
        ],
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan.to_dict()), encoding="utf-8")

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=[],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_session_index_override",
        session_plan_path=str(plan_path),
        # This is actually the participant's first session, but session_index
        # forces the plan to pick session 2's template anyway.
        session_index=2,
    )

    assert manager.session_agenda == ["farewell_1"]


def test_reset_history_from_session_truncates_before_new_session_starts(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    _seed_ended_sessions(tmp_path, "p_reset_history", count=3)

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_reset_history",
        reset_history_from_session=2,
    )

    # 1 retained (seed_0) session + this new one.
    assert manager._current_session_number() == 2

    manager.run()

    with open(tmp_path / "participants" / "p_reset_history.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    assert len(data["sessions"]) == 2
    assert data["sessions"][0]["dialog_ids"] == ["seed_dialog_0"]
    assert data["sessions"][1]["dialog_ids"] == ["greeting_1"]


def test_resume_skips_already_run_dialogs_and_continues_same_session(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(
        tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, FAREWELL_DOC]
    )

    # Simulate a crash mid-session: greeting_1 and step_1 already ran, but
    # end_session() was never reached, so nothing merged into
    # completed_dialogs/topics_of_interest yet.
    seed = ConversationState(base_dir=str(tmp_path), participant_id="p_resume")
    crashed_session_id = seed.start_session(participant_id="p_resume", run_id="crashed_run")
    seed.add_dialog_id(crashed_session_id, "greeting_1")
    seed.add_dialog_id(crashed_session_id, "step_1")
    seed.save_participant_transcript(seed.participant_id)

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=["greeting_1", "step_1", "step_2", "farewell_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_resume",
        resume=True,
    )

    assert manager.session_id == crashed_session_id

    manager.run()

    # greeting_1 and step_1 are skipped even though greeting_1's dialog type
    # (functional) has no ExcludeIfSeenRule of its own.
    assert say_texts(agent) == ["Step 2", "Bye!"]

    with open(tmp_path / "participants" / "p_resume.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    assert len(data["sessions"]) == 1
    assert data["sessions"][0]["session_id"] == crashed_session_id
    assert data["sessions"][0]["dialog_ids"] == ["greeting_1", "step_1", "step_2", "farewell_1"]
    assert session_completed(data["sessions"][0])


def test_resume_with_nothing_to_resume_behaves_like_fresh_session(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    agent = make_mock_agent()

    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_resume_nothing",
        resume=True,
    )

    assert manager.session_id == "sess_0001"
    manager.run()

    assert say_texts(agent) == ["Hello!"]


def test_resume_false_default_does_not_check_for_incomplete_sessions(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])

    seed = ConversationState(base_dir=str(tmp_path), participant_id="p_resume_disabled")
    crashed_session_id = seed.start_session(participant_id="p_resume_disabled", run_id="crashed_run")
    seed.add_dialog_id(crashed_session_id, "greeting_1")
    seed.save_participant_transcript(seed.participant_id)

    agent = make_mock_agent()
    manager = SessionManager(
        session_agenda=["greeting_1"],
        agent=agent,
        dialog_json_path=dialog_path,
        participant_id="p_resume_disabled",
    )

    # A brand-new, empty session is started -- the crashed one's dialog_ids
    # were never merged in (unlike resume=True, which would append the
    # incomplete Session object itself into conversation_state.sessions).
    assert len(manager.conversation_state.sessions) == 1
    assert manager.conversation_state.sessions[0].run_id != "crashed_run"
    assert manager.conversation_state.sessions[0].dialog_ids == []

    manager.run()

    assert say_texts(agent) == ["Hello!"]


def _seed_stopped_session(tmp_path, participant_id, dialog_ids, events):
    """A session that was stopped (Ctrl+C) after logging `events`."""
    seed = ConversationState(base_dir=str(tmp_path), participant_id=participant_id)
    session_id = seed.start_session(participant_id=participant_id, run_id="stopped_run")
    for dialog_id in dialog_ids:
        seed.add_dialog_id(session_id, dialog_id)
    seed.add_events(session_id, events)
    seed.save_participant_transcript(seed.participant_id)
    return session_id


def _start(dialog_id, index, timestamp):
    return {"timestamp": timestamp, "role": "system", "type": "dialog_start", "dialog_id": dialog_id,
            "agenda_index": index}


def _end(dialog_id, timestamp):
    return {"timestamp": timestamp, "role": "system", "type": "dialog_end", "dialog_id": dialog_id}


STOPPED = {"role": "system", "type": "session_end", "completed": False, "reason": "stopped"}


def test_dialog_start_logs_its_agenda_index(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, FAREWELL_DOC])
    manager = SessionManager(
        session_agenda=["greeting_1", {"type": "narrative_slot", "thread": "thread_a"}, "farewell_1"],
        agent=make_mock_agent(), dialog_json_path=dialog_path, participant_id="p_index",
    )
    manager.run()

    with open(tmp_path / "participants" / "p_index.json", "r", encoding="utf-8") as f:
        events = json.load(f)["sessions"][0]["events"]
    starts = [(e["dialog_id"], e["agenda_index"]) for e in events if e["type"] == "dialog_start"]
    assert starts == [("greeting_1", 0), ("step_1", 1), ("farewell_1", 2)]


def test_resume_continues_the_interrupted_slot_instead_of_earlier_slots(tmp_path, monkeypatch, make_mock_agent):
    """Stopped during the 2nd slot: the 1st slot (chitchat) must not run again on resume."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(
        tmp_path, [GREETING_DOC, CHITCHAT_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, FAREWELL_DOC]
    )
    agenda = [
        "greeting_1",
        {"type": "chitchat_slot", "bounds": {"count_min": 0, "count_max": 1}},
        {"type": "narrative_slot", "thread": "thread_a", "bounds": {"count_min": 2, "count_max": 2}},
        "farewell_1",
    ]
    # chitchat_1 is left unused on purpose: before resume knew the agenda position, the
    # chitchat slot started over and picked it.
    _seed_stopped_session(tmp_path, "p_slot", ["greeting_1", "step_1"], [
        _start("greeting_1", 0, "2026-12-07 10:00:00"),
        _end("greeting_1", "2026-12-07 10:01:00"),
        _start("step_1", 2, "2026-12-07 10:01:00"),
        _end("step_1", "2026-12-07 10:01:30"),
        {**STOPPED, "timestamp": "2026-12-07 10:01:30"},
    ])

    agent = make_mock_agent()
    manager = SessionManager(session_agenda=agenda, agent=agent, dialog_json_path=dialog_path,
                             participant_id="p_slot", resume=True)
    manager.run()

    assert say_texts(agent) == ["Step 2", "Bye!"]
    with open(tmp_path / "participants" / "p_slot.json", "r", encoding="utf-8") as f:
        events = json.load(f)["sessions"][0]["events"]
    resume = next(e for e in events if e["type"] == "session_resume")
    assert (resume["agenda_index"], resume["slot_dialogs"], resume["slot_seconds"]) == (2, 1, 30)


def test_resume_does_not_restart_a_timed_slot_whose_time_is_used_up(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, FAREWELL_DOC])
    timed = {"count_min": None, "count_max": None, "duration_min": 60, "duration_max": 60}
    agenda = ["greeting_1", {"type": "narrative_slot", "thread": "thread_a", "bounds": timed}, "farewell_1"]
    # 40s in the slot in the first run, 25s after the first resume: 65s >= 60s.
    _seed_stopped_session(tmp_path, "p_timed", ["greeting_1", "step_1"], [
        _start("greeting_1", 0, "2026-12-07 10:00:00"),
        _start("step_1", 1, "2026-12-07 10:01:00"),
        {**STOPPED, "timestamp": "2026-12-07 10:01:40"},
        {"timestamp": "2026-12-07 10:05:00", "role": "system", "type": "session_resume", "agenda_index": 1},
        _start("step_1", 1, "2026-12-07 10:05:00"),
        {**STOPPED, "timestamp": "2026-12-07 10:05:25"},
    ])

    assert SessionManager._seconds_in_agenda_item(
        ConversationState(base_dir=str(tmp_path), participant_id="p_timed").find_incomplete_session().events, 1
    ) == 65

    agent = make_mock_agent()
    SessionManager(session_agenda=agenda, agent=agent, dialog_json_path=dialog_path,
                   participant_id="p_timed", resume=True).run()

    assert say_texts(agent) == ["Bye!"]


def test_resume_of_a_session_logged_without_agenda_index_skips_slots_before_the_last_fixed_dialog(
        tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(
        tmp_path, [GREETING_DOC, CHITCHAT_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, FAREWELL_DOC]
    )
    agenda = [
        "greeting_1",
        {"type": "chitchat_slot", "bounds": {"count_min": 0, "count_max": 1}},
        "step_1",
        {"type": "narrative_slot", "thread": "thread_a"},
        "farewell_1",
    ]
    _seed_stopped_session(tmp_path, "p_legacy", ["greeting_1", "step_1"], [
        {"role": "system", "type": "dialog_start", "dialog_id": "greeting_1"},
        {"role": "system", "type": "dialog_end", "dialog_id": "greeting_1"},
        {"role": "system", "type": "dialog_start", "dialog_id": "step_1"},
        {"role": "system", "type": "dialog_end", "dialog_id": "step_1"},
    ])

    agent = make_mock_agent()
    SessionManager(session_agenda=agenda, agent=agent, dialog_json_path=dialog_path,
                   participant_id="p_legacy", resume=True).run()

    assert say_texts(agent) == ["Step 2", "Bye!"]


def test_resume_runs_an_interrupted_dialog_again(tmp_path, monkeypatch, make_mock_agent):
    """Stopped twice in a slot: the interrupted dialogs are still eligible, so the slot is not empty."""
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, NARRATIVE_STEP1_DOC, NARRATIVE_STEP2_DOC, FAREWELL_DOC])
    agenda = ["greeting_1",
              {"type": "narrative_slot", "thread": "thread_a", "bounds": {"count_min": 2, "count_max": 2}},
              "farewell_1"]
    _seed_stopped_session(tmp_path, "p_interrupted", ["greeting_1", "step_1"], [
        _start("greeting_1", 0, "2026-12-07 10:00:00"),
        _end("greeting_1", "2026-12-07 10:00:30"),
        _start("step_1", 1, "2026-12-07 10:00:30"),
        {**STOPPED, "timestamp": "2026-12-07 10:00:40"},
        _start("step_1", 1, "2026-12-07 10:02:00"),
        {**STOPPED, "timestamp": "2026-12-07 10:02:10"},
    ])

    agent = make_mock_agent()
    SessionManager(session_agenda=agenda, agent=agent, dialog_json_path=dialog_path,
                   participant_id="p_interrupted", resume=True).run()

    assert say_texts(agent) == ["Step 1", "Step 2", "Bye!"]


def test_resume_runs_an_interrupted_fixed_dialog_again(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC, FAREWELL_DOC])
    _seed_stopped_session(tmp_path, "p_interrupted_fixed", ["greeting_1"], [
        _start("greeting_1", 0, "2026-12-07 10:00:00"),
        {**STOPPED, "timestamp": "2026-12-07 10:00:10"},
    ])

    agent = make_mock_agent()
    SessionManager(session_agenda=["greeting_1", "farewell_1"], agent=agent, dialog_json_path=dialog_path,
                   participant_id="p_interrupted_fixed", resume=True).run()

    assert say_texts(agent) == ["Hello!", "Bye!"]


def test_persist_state_off_stores_nothing(tmp_path, monkeypatch, make_mock_agent):
    datastore = Mock()
    monkeypatch.setattr("nardial.user_model._HAS_REDIS_DS", True)
    monkeypatch.setattr("nardial.user_model.RedisDatastoreConf", Mock())
    monkeypatch.setattr("nardial.user_model.RedisDatastore", datastore)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])
    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.chdir(workdir)

    manager = SessionManager(session_agenda=["greeting_1"], agent=make_mock_agent(), dialog_json_path=dialog_path,
                             participant_id="p1", persist_state=False)
    manager.run()

    assert list(workdir.iterdir()) == []
    datastore.assert_not_called()
    assert manager.conversation_state.completed_dialogs == ["greeting_1"]


def test_user_model_uses_the_redis_settings(monkeypatch):
    """With wrong settings the user model is only kept in memory, with just a warning."""
    conf = Mock()
    monkeypatch.setattr("nardial.user_model._HAS_REDIS_DS", True)
    monkeypatch.setattr("nardial.user_model._datastore_failed", False)
    monkeypatch.setattr("nardial.user_model.RedisDatastoreConf", conf)
    monkeypatch.setattr("nardial.user_model.RedisDatastore", Mock())
    monkeypatch.setenv("DB_IP", "192.168.0.10")
    monkeypatch.setenv("DB_PORT", "6400")
    monkeypatch.setenv("DB_PASS", "another password")

    UserModel()

    used = conf.call_args.kwargs
    assert (used["host"], used["port"], used["password"]) == ("192.168.0.10", 6400, "another password")


def test_require_redis_datastore_stops_at_the_start(tmp_path, monkeypatch, make_mock_agent):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("nardial.user_model._datastore_failed", False)
    dialog_path = write_dialog_json(tmp_path, [GREETING_DOC])

    with pytest.raises(RuntimeError, match="required"):
        SessionManager(session_agenda=["greeting_1"], agent=make_mock_agent(), dialog_json_path=dialog_path,
                       participant_id="p1", require_redis_datastore=True)
