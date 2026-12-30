"""Periodic inserts in a session that is stopped and resumed (`SessionManager(resume=True)`)."""
import importlib
import json
from datetime import datetime, timedelta

import pytest

from nardial.agenda.periodic import PeriodicInsert
from nardial.conversation_state import ConversationState
from nardial.session_log import TIMESTAMP_FORMAT
from nardial.session_manager import SessionManager


def doc(dialog_id, type_, **fields):
    return {"id": dialog_id, "type": type_, "moves": [{"type": "say", "text": dialog_id}], **fields}


DIALOGS = (
    [doc("greeting", "functional", functional_type="greeting"), doc("farewell", "functional", functional_type="farewell")]
    + [doc(f"insert_{i}", "functional", functional_type="interlude") for i in (1, 2)]
    + [doc(f"step_{i}", "narrative", thread="main", position=i) for i in range(1, 7)]
    + [doc(f"story_{i}", "narrative", thread="story", position=i) for i in range(1, 4)]
)
INSERTS = ["insert_1", "insert_2"]


def slot(thread, count=None, seconds=None, periodic=None):
    bounds = {"count_min": count, "count_max": count, "duration_min": seconds, "duration_max": seconds}
    item = {"type": "narrative_slot", "thread": thread, "bounds": bounds}
    return {**item, "periodic": periodic} if periodic else item


class World:
    """Runs sessions on a fake clock; every dialog says one line, which takes 10 s (inserts 5 s).

    The participant files are kept in memory as JSON. These tests save thousands of times, which takes
    minutes on Windows. test_conversation_state.py and test_session_manager.py use real files.
    """

    def __init__(self, tmp_path, monkeypatch, make_mock_agent):
        self.now = 0.0
        self.files = {}
        self.make_mock_agent = make_mock_agent
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(ConversationState, "_atomic_write_json", staticmethod(self.write))
        monkeypatch.setattr(ConversationState, "_read_participant_files",
                            lambda state, participant_id, retry=True: (self.sessions(participant_id), []))
        (tmp_path / "dialogs.json").write_text(json.dumps(DIALOGS), encoding="utf-8")
        monkeypatch.setattr("nardial.agenda.resolver.monotonic", lambda: self.now)
        for module in ("session_log", "mini_dialogs", "conversation_state", "session_manager"):
            if hasattr(importlib.import_module(f"nardial.{module}"), "now_timestamp"):
                monkeypatch.setattr(f"nardial.{module}.now_timestamp", lambda: (
                    datetime(2026, 1, 1) + timedelta(seconds=self.now)).strftime(TIMESTAMP_FORMAT))

    def write(self, path, data, **_kwargs):
        self.files[path.stem] = json.dumps(data)

    def sessions(self, participant):
        return json.loads(self.files[participant])["sessions"] if participant in self.files else []

    def run(self, participant, agenda, inserts=None, stop_at=None, resume=False):
        """Run a session and return the dialogs that finished; `stop_at` interrupts the dialog at that position."""
        finished = []
        agent = self.make_mock_agent()

        def say(*args, **kwargs):
            if len(finished) == stop_at:
                raise KeyboardInterrupt
            text = kwargs.get("text", args[0] if args else None)
            finished.append(text)
            self.now += 5 if text in INSERTS else 10

        agent.say.side_effect = say
        manager = SessionManager(session_agenda=agenda, agent=agent, dialog_json_path="dialogs.json",
                                 participant_id=participant, inserts=inserts, resume=resume)
        try:
            manager.run()
        except KeyboardInterrupt:
            pass
        return finished


@pytest.fixture
def world(tmp_path, monkeypatch, make_mock_agent):
    return World(tmp_path, monkeypatch, make_mock_agent)


SCENARIOS = {
    "slot_time": (["greeting", slot("main", seconds=60, periodic={"dialog_ids": INSERTS, "every_seconds": 20}),
                   "farewell"], None),
    "slot_time_exact": (["greeting", slot("main", count=3, periodic={
        "dialog_ids": INSERTS, "every_seconds": 15, "min_inserts": 4, "max_inserts": 4}), "farewell"], None),
    "slot_spacing": (["greeting", slot("main", count=6, periodic={
        "dialog_ids": INSERTS, "every_seconds": 15, "align": "spacing"}), "farewell"], None),
    "slot_dialogs": (["greeting", slot("main", count=5, periodic={
        "dialog_ids": INSERTS, "every_dialogs": 2, "first_after": 1}), "farewell"], None),
    "agenda_time": (["greeting", slot("main", count=3), slot("story", count=3), "farewell"],
                    [PeriodicInsert(INSERTS, every_seconds=25)]),
    "agenda_dialogs": (["greeting", slot("main", count=3), slot("story", count=3), "farewell"],
                       [PeriodicInsert(INSERTS, every_dialogs=2, exclude_types=["functional"])]),
    "agenda_window": (["greeting", slot("main", count=3), slot("story", count=3), "farewell"],
                      [PeriodicInsert(INSERTS, every_seconds=25, min_inserts=1, start_after="step_1",
                                      stop_before="story_2")]),
    "agenda_time_min": (["greeting", slot("main", count=6), "farewell"],
                        [PeriodicInsert(INSERTS, every_seconds=25, min_inserts=2)]),
    "agenda_end": (["greeting", slot("main", count=2)],
                   [PeriodicInsert(INSERTS, every_seconds=500, min_inserts=3)]),
    "two_agenda_inserts": (["greeting", slot("main", count=6), "farewell"],
                           [PeriodicInsert("insert_1", every_dialogs=2), PeriodicInsert("insert_2", every_dialogs=3)]),
    "slot_and_agenda": (["greeting", slot("main", count=6, periodic={"dialog_id": "insert_1", "every_dialogs": 2}),
                         "farewell"], [PeriodicInsert("insert_2", every_dialogs=3)]),
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_stopped_session_continues_as_if_it_was_never_stopped(world, name):
    agenda, inserts = SCENARIOS[name]
    complete = world.run("complete", agenda, inserts)
    assert any(d in INSERTS for d in complete)

    for stop_at in range(len(complete)):
        before = world.run(f"p{stop_at}", agenda, inserts, stop_at=stop_at)
        assert before == complete[:stop_at]
        world.now += 1007   # the time until the resume must not count
        after = world.run(f"p{stop_at}", agenda, inserts, resume=True)
        assert before + after == complete, f"stopped during {complete[stop_at]} (dialog {stop_at})"


def test_a_session_can_be_stopped_and_resumed_twice(world):
    agenda, inserts = SCENARIOS["agenda_time"]
    complete = world.run("complete", agenda, inserts)

    ran = world.run("p", agenda, inserts, stop_at=3)
    world.now += 1007  # not a multiple of the period
    ran += world.run("p", agenda, inserts, stop_at=3, resume=True)
    world.now += 1007  # not a multiple of the period
    ran += world.run("p", agenda, inserts, resume=True)

    assert ran == complete


def test_inserts_are_marked_in_the_session_log(world):
    agenda = ["greeting", slot("main", count=3, periodic={"dialog_id": "insert_1", "every_dialogs": 2}), "farewell"]
    world.run("p", agenda, [PeriodicInsert("insert_2", every_dialogs=4)])

    events = world.sessions("p")[0]["events"]
    starts = [(e["dialog_id"], e["agenda_index"], e.get("inserted_by")) for e in events if e["type"] == "dialog_start"]
    assert starts == [
        ("greeting", 0, None), ("step_1", 1, None), ("step_2", 1, None), ("insert_1", 1, "slot"),
        ("step_3", 1, None), ("insert_2", 1, "agenda:0"), ("farewell", 2, None),
    ]


def test_an_insert_with_its_own_eligibility_policy_can_repeat_a_narrative_dialog(world):
    from nardial.eligibility import EligibilityPolicy
    insert = PeriodicInsert("story_1", every_dialogs=1, eligibility_policy=EligibilityPolicy([]))

    ran = world.run("p", [slot("main", count=3)], [insert])

    assert ran == ["step_1", "story_1", "step_2", "story_1", "step_3"]
