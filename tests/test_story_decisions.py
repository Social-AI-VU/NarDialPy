"""A decision of the participant picks the version of a chapter, and the story continues after it."""
import json

import pytest

from nardial.agenda.items import AgendaContext, NarrativeSlot
from nardial.agenda.slot_bounds import SlotBounds
from nardial.agenda.resolver import resolve_agenda
from nardial.authoring.checks import check_story
from nardial.authoring.factory import DialogFactory
from nardial.authoring.loader import dialog_to_doc
from nardial.dialog_registry import DialogRegistry
from nardial.eligibility import variable_dependency_met
from nardial.mini_dialogs import MiniDialog
from nardial.session_manager import SessionManager
from nardial.user_model import UserModel

ASK_PATH = {"type": "ask_options", "text": "Where to?", "options": ["cave", "deep sea"], "set_variable": "path"}


def chapter(dialog_id, position, condition=None, moves=None, **extra):
    return {"id": dialog_id, "type": "narrative", "thread": "story", "position": position,
            "variable_dependencies": [condition] if condition else [],
            "moves": moves or [{"type": "say", "text": dialog_id}], **extra}


START = chapter("start", 1, moves=[ASK_PATH])
CAVE = chapter("cave", 2, {"variable": "path", "is": "cave"})
SEA = chapter("sea", 2, {"variable": "path", "is": "deep sea"})
DEFAULT = chapter("default", 2)
END = chapter("end", 3)


def build(*docs):
    return DialogRegistry.build([DialogFactory.from_json(doc) for doc in docs])


@pytest.mark.parametrize("condition, value, expected", [
    ({"is": "cave"}, "cave", True),
    ({"is": "cave"}, " Cave", True),
    ({"is": "cave"}, "sea", False),
    ({"is": ["cave", "sea"]}, "sea", True),
    ({"is_not": "cave"}, "sea", True),
    ({"is_not": ["cave", "sea"]}, "sea", False),
    # Redis can return a number as text, and Dialogflow gives whole numbers as floats.
    ({"is": 4}, "4", True),
    ({"is": 4}, 4.0, True),
    ({"is": False}, False, True),
    # Not set: only fits when the variable is not required.
    ({"is": "cave"}, None, False),
    ({"is_not": "cave"}, None, False),
    ({"is_not": "cave", "required": False}, None, True),
    ({"is": "cave", "required": False}, "sea", False),
])
def test_value_conditions(condition, value, expected):
    user_model = {} if value is None else {"path": value}

    assert variable_dependency_met({"variable": "path", **condition}, user_model) is expected


@pytest.mark.parametrize("condition", [
    {"is": "cave", "is_not": "sea"}, {"is": []}, {"is": None}, {"is_not": [{"a": 1}]},
])
def test_invalid_conditions_are_rejected(condition):
    assert DialogFactory.validate_doc(chapter("cave", 2, {"variable": "path", **condition}))


def test_conditions_survive_load_and_save():
    saved = dialog_to_doc(DialogFactory.from_json(CAVE))

    assert saved["variable_dependencies"] == [{"variable": "path", "required": True, "is": "cave"}]


@pytest.mark.parametrize("user_model, expected", [
    ({"path": "cave"}, ["start", "cave", "end"]),
    ({"path": "deep sea"}, ["start", "sea", "end"]),
    ({"path": "forest"}, ["start", "default", "end"]),
    ({}, ["start", "default", "end"]),
])
def test_story_runs_one_version_and_continues(user_model, expected):
    context = AgendaContext(registry=build(START, CAVE, SEA, DEFAULT, END), user_model=user_model)
    ran = []
    for dialog in resolve_agenda([NarrativeSlot("story", SlotBounds(count_min=9, count_max=9))], context):
        ran.append(dialog.dialog_id)
        context.mark_completed(dialog.dialog_id)

    assert ran == expected


def test_only_one_of_two_versions_without_conditions_runs():
    context = AgendaContext(registry=build(chapter("a", 1), chapter("b", 1), chapter("end", 2)))
    first = NarrativeSlot("story").resolve(context)
    context.mark_completed(first.dialog_id)

    assert first.dialog_id in ("a", "b")
    assert NarrativeSlot("story").resolve(context).dialog_id == "end"


@pytest.mark.parametrize("done, expected", [("cave", "cave_scary"), ("sea", "other")])
def test_version_that_follows_an_earlier_version_goes_first(done, expected):
    """The more specific version wins; "start" has one version, so depending on it gives no priority."""
    registry = build(START, CAVE, SEA,
                     chapter("cave_part2", 3, dependencies=["cave"]),
                     chapter("cave_scary", 3, {"variable": "scary", "is": "yes"}, dependencies=["cave"]),
                     chapter("other", 3))
    context = AgendaContext(registry=registry, completed_ids=["start", done], user_model={"scary": "yes"})
    assert {NarrativeSlot("story").resolve(context).dialog_id for _ in range(20)} == {expected}

    if done == "cave":
        context.user_model["scary"] = "no"
        assert {NarrativeSlot("story").resolve(context).dialog_id for _ in range(20)} == {"cave_part2"}


def test_dependency_that_only_sets_the_order_gives_no_priority():
    context = AgendaContext(registry=build(START, chapter("a", 2, dependencies=["start"]), chapter("b", 2)),
                            completed_ids=["start"])
    assert {NarrativeSlot("story").resolve(context).dialog_id for _ in range(50)} == {"a", "b"}


def test_stuck_story_waits_and_says_why(caplog):
    context = AgendaContext(registry=build(START, CAVE, SEA, END), completed_ids=["start"],
                            user_model={"path": "forest"})

    assert NarrativeSlot("story").resolve(context) is None
    assert "cannot continue" in caplog.text and "path is 'cave' (now 'forest')" in caplog.text

    context.user_model["path"] = "cave"
    assert NarrativeSlot("story").resolve(context).dialog_id == "cave"


@pytest.mark.parametrize("docs, expected", [
    ([START, CAVE, SEA, DEFAULT, END], []),
    ([START, CAVE, SEA], ["no default version"]),
    ([CAVE, DEFAULT], ["no dialog sets that variable"]),
    ([START, chapter("sea", 2, {"variable": "path", "is": "sea"}), DEFAULT], ["compares 'path' with 'sea'"]),
    ([START, CAVE, DEFAULT, chapter("end", 3, dependencies=["cave"])], ["may not continue after 'default'"]),
    # Each version follows its own version of the chapter before.
    ([START, CAVE, DEFAULT, chapter("end_a", 3, dependencies=["cave"]),
      chapter("end_b", 3, dependencies=["default"])], []),
    # The version after "default" has a condition that may not fit.
    ([START, CAVE, DEFAULT, chapter("end_a", 3, dependencies=["cave"]),
      chapter("end_b", 3, {"variable": "path", "is": "deep sea"})], ["may not continue after 'default'"]),
    ([chapter("end", 3, dependencies=["strat"])], ["there is no such dialog"]),
    ([START, {"id": "hi", "type": "functional", "functional_type": "greeting", "moves": [],
              "variable_dependencies": [{"variable": "path", "is": "cave"}]}], ["ignore variable_dependencies"]),
    # A question inside a branch counts, and an open answer can be anything.
    ([chapter("start", 1, moves=[{"type": "branch", "on": "outcome", "cases": {
        "x": [{"type": "ask_open", "text": "Where to?", "set_variable": "path"}]}}]), CAVE, DEFAULT], []),
])
def test_check_story(docs, expected):
    warnings = check_story(build(*docs))

    assert len(warnings) == len(expected), warnings
    assert all(text in warning for text, warning in zip(expected, warnings))


def test_open_value_keeps_accented_letters():
    assert MiniDialog.extract_open_value("ik woon in België") == "België"


def test_decision_picks_the_chapter_in_a_later_session(tmp_path, monkeypatch, make_mock_agent):
    """The option of two words is stored whole, and session 2 continues from what session 1 saved."""
    monkeypatch.chdir(tmp_path)
    store = {}
    monkeypatch.setattr(UserModel, "_ensure_loaded", lambda self: self._cache.update(store))
    original_update = UserModel.update

    def update(self, mapping=None, **kwargs):
        original_update(self, mapping, **kwargs)
        store.update(json.loads(json.dumps({**(mapping or {}), **kwargs})))

    monkeypatch.setattr(UserModel, "update", update)
    path = tmp_path / "dialogs.json"
    path.write_text(json.dumps([START, CAVE, SEA, DEFAULT, END]), encoding="utf-8")

    def run_session(count):
        agent = make_mock_agent()
        agent.ask_options.return_value = "deep sea"
        SessionManager(session_agenda=[{"type": "narrative_slot", "thread": "story",
                                        "bounds": {"count_min": count, "count_max": count}}],
                       agent=agent, dialog_json_path=str(path), participant_id="p_story").run()
        return [call.args[0] for call in agent.say.call_args_list]

    assert run_session(1) == []
    assert store["path"] == "deep sea"
    assert run_session(2) == ["sea", "end"]
