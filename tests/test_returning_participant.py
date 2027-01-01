"""What happens when a participant returns: continue, repeat the session, or start over.

Every test runs several sessions, each with a new SessionManager, like separate runs of a program.
"""
import json
import logging
from types import SimpleNamespace

import pytest

from nardial.agenda.items import AgendaContext
from nardial.authoring import load_dialog_registry
from nardial.conversation_state import ConversationState
from nardial.eligibility import ineligibility_reasons
from nardial.session_manager import SessionManager

DIALOGS = [
    {"id": "greeting", "type": "functional", "functional_type": "greeting",
     "moves": [{"type": "say", "text": "Hello %name%!"}]},
    {"id": "pets", "type": "chitchat", "moves": [{"type": "say", "text": "Pets"}]},
    {"id": "music", "type": "chitchat", "moves": [{"type": "say", "text": "Music"}]},
]
PLAN = {"plan_id": "study", "sessions": [
    {"session_index": 1, "agenda": ["greeting", "pets"]},
    {"session_index": 2, "agenda": ["greeting", "pets", "music"]},
    {"session_index": 3, "agenda": ["greeting"]},
]}


class FakeDatastore:
    """Stands in for SIC's Redis datastore component; ``records`` outlives a run."""

    def __init__(self):
        self.records = {}
        self.fail_on = None

    def request(self, request, timeout=None):
        if request.kind == self.fail_on:
            raise TimeoutError("no reply")
        record = self.records.setdefault(request.scope_id, {})
        if request.kind == "get":
            return SimpleNamespace(keyvalues=dict(record))
        if request.kind == "set":
            record.update(request.keyvalues)
        if request.kind == "delete":
            for key in request.keys:
                record.pop(key, None)


@pytest.fixture
def datastore(monkeypatch):
    store = FakeDatastore()
    module = "nardial.user_model."
    monkeypatch.setattr(module + "_HAS_REDIS_DS", True)
    monkeypatch.setattr(module + "_datastore_failed", False)
    monkeypatch.setattr(module + "RedisDatastoreConf", lambda **kwargs: None)
    monkeypatch.setattr(module + "RedisDatastore", lambda conf: store)
    for name, kind in [("GetScopedRecordRequest", "get"), ("SetScopedKeyValuesRequest", "set"),
                       ("DeleteScopedKeyValuesRequest", "delete")]:
        monkeypatch.setattr(module + name, lambda kind=kind, **kwargs: SimpleNamespace(kind=kind, **kwargs))
    return store


@pytest.fixture(params=["datastore", "file only"])
def storage(request):
    """Options for SessionManager: with a datastore that is available, or without one."""
    if request.param == "datastore":
        request.getfixturevalue("datastore")
        return {}
    return {"use_redis_datastore": False}


@pytest.fixture
def start(tmp_path, monkeypatch, make_mock_agent):
    """Start a new run for a participant; returns the SessionManager, before the session runs."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dialogs.json").write_text(json.dumps(DIALOGS), encoding="utf-8")
    (tmp_path / "plan.json").write_text(json.dumps(PLAN), encoding="utf-8")

    def _start(participant_id="1", **options):
        return SessionManager(session_agenda=[], agent=make_mock_agent(), dialog_json_path="dialogs.json",
                              session_plan_path="plan.json", participant_id=participant_id,
                              print_session_history=False, **options)
    return _start


def run(manager, name=None):
    """Run the session; ``name`` is what the robot learns in it. Returns the dialogs that ran."""
    if name:
        manager.conversation_state.user_model.update({"name": name, "pet": "cat"})
    manager.run()
    return manager.conversation_state.sessions[-1].dialog_ids


def saved(tmp_path, participant_id="1"):
    return json.loads((tmp_path / "participants" / f"{participant_id}.json").read_text(encoding="utf-8"))


def backups(tmp_path):
    return [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "participants" / "backups").glob("*.json")]


def test_continue_is_the_next_session_with_memory(start, storage):
    assert run(start(**storage), name="Sam") == ["greeting", "pets"]

    second = start(**storage)
    assert second._session_number() == 2
    assert second.conversation_state.user_model.get("name") == "Sam"
    assert run(second) == ["greeting", "music"]  # the plan of session 2, without pets: that is done

    assert start(**storage)._session_number() == 3


def test_repeat_session_keeps_the_number_memory_and_earlier_log(start, storage, tmp_path):
    run(start(**storage), name="Sam")
    run(start(**storage))

    repeat = start(returning_participant="repeat_session", **storage)
    assert repeat._session_number() == 2
    assert repeat.conversation_state.user_model.get("name") == "Sam"
    assert run(repeat) == ["greeting"]

    sessions = saved(tmp_path)["sessions"]
    assert [s["session_id"] for s in sessions] == ["sess_0001", "sess_0002", "sess_0003"]
    assert [s["metadata"]["session_number"] for s in sessions] == [1, 2, 2]
    assert start(**storage)._session_number() == 3


def test_start_over_forgets_everything_and_keeps_a_copy(start, storage, tmp_path):
    run(start(**storage), name="Sam")
    run(start("10", **storage), name="Alex")

    fresh = start(returning_participant="start_over", **storage)
    assert fresh._session_number() == 1
    assert fresh.conversation_state.user_model.get("name") is None
    assert fresh.conversation_state.user_model.get("pet") is None
    assert run(fresh) == ["greeting", "pets"]
    assert len(saved(tmp_path)["sessions"]) == 1

    [copy] = backups(tmp_path)
    assert copy["variables"] == {"name": "Sam", "pet": "cat"}
    assert copy["sessions"][0]["dialog_ids"] == ["greeting", "pets"]
    # Nothing comes back in a next run, and another participant is not affected.
    assert start(**storage).conversation_state.user_model.get("name") is None
    assert start("10", **storage).conversation_state.user_model.get("name") == "Alex"


@pytest.mark.parametrize("choice", ["continue", "repeat_session", "start_over"])
def test_new_participant_starts_at_session_1(start, storage, tmp_path, choice):
    manager = start(returning_participant=choice, **storage)
    assert manager._session_number() == 1
    assert run(manager) == ["greeting", "pets"]
    assert backups(tmp_path) == []


def test_partial_reset_puts_the_variables_back(start, storage, tmp_path):
    run(start(**storage), name="Sam")
    second = start(**storage)
    second.conversation_state.user_model["later"] = "yes"
    run(second, name="Wrong")

    reset = start(reset_history_from_session=2, **storage)
    assert reset._session_number() == 2
    assert reset.conversation_state.user_model.get("name") == "Sam"
    assert reset.conversation_state.user_model.get("later") is None
    assert backups(tmp_path)[0]["variables"]["later"] == "yes"
    assert run(reset) == ["greeting", "music"]


def test_partial_reset_counts_session_numbers_not_log_entries(start, storage):
    run(start(**storage))
    run(start(**storage))
    run(start(returning_participant="repeat_session", **storage))
    run(start(**storage))

    reset = start(reset_history_from_session=3, **storage)
    assert reset._session_number() == 3
    assert [s.session_id for s in reset.conversation_state.sessions] == [f"sess_000{n}" for n in (1, 2, 3, 4)]


@pytest.mark.parametrize("fail_on", ["get", "delete", "set"])
def test_start_over_stops_when_the_datastore_fails(start, datastore, tmp_path, fail_on):
    run(start(), name="Sam")
    before = saved(tmp_path)

    datastore.fail_on = fail_on
    with pytest.raises(RuntimeError):
        start(returning_participant="start_over")
    assert saved(tmp_path) == before


def test_start_over_removes_nothing_when_the_copy_fails(start, datastore, tmp_path, monkeypatch):
    run(start(), name="Sam")
    before, record = saved(tmp_path), dict(datastore.records["1"])
    (tmp_path / "participants" / "backups").write_text("not a folder", encoding="utf-8")

    with pytest.raises(OSError):
        start(returning_participant="start_over")
    assert saved(tmp_path) == before
    assert datastore.records["1"] == record


def test_start_over_stops_when_the_expected_datastore_is_missing(start):
    # The old variables would come back as soon as the datastore is available again.
    with pytest.raises(RuntimeError, match="datastore is not available"):
        start(returning_participant="start_over")


def test_start_over_does_not_overwrite_an_unreadable_file(start, tmp_path):
    run(start(use_redis_datastore=False))
    path = tmp_path / "participants" / "1.json"
    path.write_text("{ broken", encoding="utf-8")

    with pytest.raises(RuntimeError, match="cannot be read"):
        start(returning_participant="start_over", use_redis_datastore=False)
    assert path.read_text(encoding="utf-8") == "{ broken"


def test_sessions_of_earlier_versions_count_by_position(tmp_path):
    state = ConversationState(base_dir=str(tmp_path), participant_id="1")
    for _ in range(2):
        state.end_session(state.start_session(participant_id="1"))
    path = tmp_path / "participants" / "1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for session in data["sessions"]:
        session["metadata"] = {}
    path.write_text(json.dumps(data), encoding="utf-8")

    later = ConversationState(base_dir=str(tmp_path), participant_id="1")
    later.start_session(participant_id="1")
    assert later.current_session_number() == 3


def test_resume_keeps_the_session_number(start, storage):
    run(start(**storage))
    interrupted = start(**storage)
    interrupted.conversation_state.save()

    resumed = start(resume=True, **storage)
    assert resumed.session_id == interrupted.session_id
    assert resumed._session_number() == 2


def test_without_participant_every_run_is_session_1(start):
    run(start(None))
    assert start(None)._session_number() == 1


@pytest.mark.parametrize("options", [
    {"returning_participant": "again"},
    {"returning_participant": "start_over", "resume": True},
    {"returning_participant": "start_over", "reset_history_from_session": 2},
    {"returning_participant": "start_over", "persist_state": False},
    {"returning_participant": "start_over", "participant_id": None},
    {"returning_participant": "repeat_session", "session_index": 1},
])
def test_wrong_combinations_are_refused(start, options):
    with pytest.raises(ValueError, match="returning_participant"):
        start(**options)


def test_says_which_session_it_is_and_why_a_dialog_is_skipped(start, storage, caplog):
    caplog.set_level(logging.INFO, logger="nardial")
    run(start(**storage))
    caplog.clear()

    run(start(**storage))
    assert "returns, with 1 earlier session(s)" in caplog.text
    assert "This is session 2" in caplog.text
    assert "already done and will be skipped: pets" in caplog.text
    assert "Skipped minidialog pets: already done in an earlier session" in caplog.text


def test_reason_for_skipping_a_version_of_a_chapter(tmp_path):
    def chapter(dialog_id, position, **fields):
        return {"id": dialog_id, "type": "narrative", "thread": "story", "position": position,
                "moves": [{"type": "say", "text": "..."}], **fields}

    path = tmp_path / "story.json"
    path.write_text(json.dumps([
        chapter("start", 1),
        chapter("cave", 2, variable_dependencies=[{"variable": "path", "is": "cave"}]),
        chapter("home", 2),
    ]), encoding="utf-8")
    registry, _ = load_dialog_registry(str(path))

    def reasons(dialog_id, completed, **variables):
        context = AgendaContext(registry=registry, completed_ids=completed, user_model=variables)
        return ineligibility_reasons(registry.get_by_id(dialog_id), context)

    assert reasons("home", []) == ["an earlier chapter of the story 'story' is not done yet"]
    assert reasons("cave", ["start"], path="sea") == ["only runs when path is 'cave'"]
    assert reasons("home", ["start", "cave"]) == ["another version of this chapter of the story 'story' is already done"]
    assert reasons("cave", ["start"], path="cave") == []
