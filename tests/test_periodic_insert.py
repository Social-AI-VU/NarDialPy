import logging

import pytest

from nardial.agenda.items import AgendaContext, AgendaItem, ChitchatSlot, FunctionalSlot, NarrativeSlot, coerce_agenda_item
from nardial.agenda.periodic import PeriodicInsert
from nardial.agenda.resolver import resolve_agenda
from nardial.agenda.slot_bounds import SlotBounds
from nardial.dialog_registry import DialogRegistry
from nardial.mini_dialogs import ChitchatDialog, FunctionalDialog, NarrativeDialog


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr("nardial.agenda.resolver.monotonic", fake)
    return fake


def make_registry(*extra, steps=30):
    steps = [NarrativeDialog(dialog_id=f"step_{i}", moves=[], thread="main", position=i) for i in range(1, steps + 1)]
    insertable = [FunctionalDialog(dialog_id=f"insert_{i}", moves=[], type="interlude") for i in (1, 2)]
    return DialogRegistry.build(steps + insertable + list(extra))


def run(agenda, context, clock, step_seconds=45.0, insert_seconds=10.0, inserts=None):
    """Run the agenda like SessionManager does, advancing the fake clock per dialog."""
    ran = []
    for dialog in resolve_agenda(agenda, context, inserts=inserts):
        ran.append((clock.now, dialog.dialog_id))
        context.mark_completed(dialog.dialog_id)
        clock.now += insert_seconds if dialog.dialog_id.startswith("insert_") else step_seconds
    return ran


def inserts(ran):
    return [(t, d) for t, d in ran if d.startswith("insert_")]


def timed_block(periodic, seconds=300):
    return NarrativeSlot(thread="main", periodic=periodic,
                         bounds=SlotBounds(count_max=None, duration_min=seconds, duration_max=seconds))


def test_inserts_every_interval_between_dialogs(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert(["insert_1", "insert_2"], every_seconds=60))

    ran = run([slot], context, clock)

    # Steps take 45 s and inserts 10 s, so each insert comes at the first gap
    # after 60, 120, 180 and 240 s, rotating through the two dialogs.
    assert inserts(ran) == [(90, "insert_1"), (145, "insert_2"), (200, "insert_1"), (255, "insert_2")]
    assert ran[-1][0] < 300


def test_inserts_do_not_count_toward_count_bounds(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=3, count_max=3),
                         periodic=PeriodicInsert("insert_1", every_seconds=10))

    ran = run([slot], context, clock, step_seconds=15, insert_seconds=1)

    assert [d for _, d in ran if d.startswith("step")] == ["step_1", "step_2", "step_3"]
    assert len(inserts(ran)) == 2


def test_missed_inserts_are_skipped_not_stacked(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60), seconds=400)

    ran = run([slot], context, clock, step_seconds=200)

    # The first step covers the 60, 120 and 180 s inserts: only one is held.
    assert inserts(ran) == [(200, "insert_1")]


def test_spacing_waits_interval_after_each_insert(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60, align="spacing"))

    ran = run([slot], context, clock, step_seconds=45, insert_seconds=30)

    # Insert at 90 ends at 120, so the next is due at 180 (first gap: 210).
    assert [t for t, _ in inserts(ran)][:2] == [90, 210]


def test_first_after_and_max_inserts(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60, first_after=0, max_inserts=2))

    ran = run([slot], context, clock)

    assert ran[0] == (0, "insert_1")
    assert len(inserts(ran)) == 2


def test_missing_or_ineligible_insert_is_skipped(clock, caplog):
    seen_chitchat = ChitchatDialog(dialog_id="seen_chitchat", moves=[])
    context = AgendaContext(registry=make_registry(seen_chitchat), completed_ids=["seen_chitchat"])
    slot = timed_block(PeriodicInsert(["does_not_exist", "seen_chitchat", "insert_1"], every_seconds=60), seconds=200)

    with caplog.at_level(logging.WARNING):
        ran = run([slot], context, clock)

    assert "does_not_exist" in caplog.text
    assert "seen_chitchat" in caplog.text
    assert inserts(ran) == [(180, "insert_1")]


def test_min_inserts_makes_up_an_insert_the_block_ran_out_of_time_for(clock):
    # Steps of 75 s: the 4th insert (due at 240 s) would fall after the block.
    def made_up_inserts(periodic):
        context = AgendaContext(registry=make_registry())
        return inserts(run([timed_block(periodic)], context, clock, step_seconds=75))

    assert len(made_up_inserts(PeriodicInsert("insert_1", every_seconds=60, max_inserts=4))) == 3
    clock.now = 0
    made_up = made_up_inserts(PeriodicInsert("insert_1", every_seconds=60, min_inserts=4, max_inserts=4))
    assert [t for t, _ in made_up] == [75, 160, 245, 330]


def test_min_inserts_catches_up_instead_of_skipping(clock):
    # Steps of 130 s cover two due moments each; without min_inserts the
    # missed ones are dropped, with it they run at later gaps or at the end.
    context = AgendaContext(registry=make_registry())
    skipping = inserts(run([timed_block(PeriodicInsert("insert_1", every_seconds=60), seconds=400)],
                           context, clock, step_seconds=130))
    assert [t for t, _ in skipping] == [130, 270]

    clock.now = 0
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60, min_inserts=4), seconds=400)
    catching_up = inserts(run([slot], context, clock, step_seconds=130))
    assert [t for t, _ in catching_up] == [130, 270, 410, 420]


def test_min_inserts_runs_missing_ones_when_the_slot_runs_out_of_dialogs(clock):
    context = AgendaContext(registry=make_registry(steps=2))
    slot = timed_block(PeriodicInsert(["insert_1", "insert_2"], every_seconds=60, min_inserts=2))

    ran = run([slot], context, clock)

    assert ran == [(0, "step_1"), (45, "step_2"), (90, "insert_1"), (100, "insert_2")]


def test_inserts_never_run_back_to_back_while_the_slot_has_dialogs(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60, min_inserts=3), seconds=400)

    ran = run([slot], context, clock, step_seconds=200)

    ids = [d for _, d in ran]
    assert all(not (a.startswith("insert_") and b.startswith("insert_")) for a, b in zip(ids[:-2], ids[1:-1]))
    assert len(inserts(ran)) == 3


def test_min_inserts_gives_up_on_dialogs_that_never_qualify(clock, caplog):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert("does_not_exist", every_seconds=60, min_inserts=3), seconds=150)

    with caplog.at_level(logging.WARNING):
        ran = run([slot], context, clock)

    assert inserts(ran) == []
    assert "only 0 of the 3 required inserts could run" in caplog.text


def test_skipped_inserts_do_not_count_toward_max_inserts(clock):
    context = AgendaContext(registry=make_registry())
    slot = timed_block(PeriodicInsert(["does_not_exist", "insert_1"], every_seconds=60, max_inserts=1))

    ran = run([slot], context, clock)

    # 90 s: does_not_exist is skipped; 135 s: insert_1 runs, and is the only one
    assert inserts(ran) == [(135, "insert_1")]


def test_reused_agenda_restarts_the_timer(clock):
    slot = timed_block(PeriodicInsert("insert_1", every_seconds=60), seconds=150)

    first = run([slot], AgendaContext(registry=make_registry()), clock)
    clock.now += 1000
    second = run([slot], AgendaContext(registry=make_registry()), clock)

    start = second[0][0]
    assert [t for t, _ in inserts(first)] == [90, 145]
    assert [t - start for t, _ in inserts(second)] == [90, 145]


def test_custom_slot_gets_inserts_by_setting_periodic(clock):
    class StepSlot(AgendaItem):
        def __init__(self):
            self.bounds = SlotBounds(count_max=None, duration_min=120, duration_max=120)
            self.periodic = PeriodicInsert("insert_1", every_seconds=60)

        def resolve(self, context):
            return NarrativeSlot(thread="main").resolve(context)

    ran = run([StepSlot()], AgendaContext(registry=make_registry()), clock)

    assert inserts(ran) == [(90, "insert_1")]


def test_periodic_is_ignored_on_an_item_without_bounds(clock):
    class Once(AgendaItem):
        bounds = None
        periodic = PeriodicInsert("insert_1", every_seconds=60, first_after=0)

        def resolve(self, context):
            return context.registry.get_by_id("step_1")

    ran = run([Once()], AgendaContext(registry=make_registry()), clock)

    assert ran == [(0, "step_1")]


@pytest.mark.parametrize("slot_type, extra, cls", [
    ("narrative_slot", {"thread": "main"}, NarrativeSlot),
    ("chitchat_slot", {}, ChitchatSlot),
    ("functional_slot", {"functional_type": "main"}, FunctionalSlot),
])
def test_coerce_slot_with_periodic(slot_type, extra, cls):
    item = coerce_agenda_item({
        "type": slot_type, **extra,
        "bounds": {"duration_max": 300},
        "periodic": {"dialog_id": "insert_1", "every_seconds": 60, "min_inserts": 4, "max_inserts": 4, "align": "spacing"},
    })

    assert isinstance(item, cls)
    assert item.periodic.to_dict() == {
        "dialog_ids": ["insert_1"], "every_seconds": 60, "every_dialogs": None, "first_after": 60,
        "max_inserts": 4, "min_inserts": 4, "align": "spacing", "exclude_types": None,
        "start_after": None, "stop_before": None,
    }


def test_coerce_slot_without_periodic_has_none():
    assert coerce_agenda_item({"type": "narrative_slot", "thread": "main"}).periodic is None


def test_coerce_periodic_on_item_that_does_not_repeat_raises():
    with pytest.raises(ValueError):
        coerce_agenda_item({"type": "dialog_ref", "id": "x", "periodic": {"dialog_id": "insert_1", "every_seconds": 60}})


@pytest.mark.parametrize("kwargs", [
    {"dialog_ids": [], "every_seconds": 60},
    {"dialog_ids": "insert_1", "every_seconds": 0},
    {"dialog_ids": "insert_1", "every_seconds": None},
    {"dialog_ids": "insert_1", "every_seconds": 60, "first_after": -1},
    {"dialog_ids": "insert_1", "every_seconds": 60, "max_inserts": -1},
    {"dialog_ids": "insert_1", "every_seconds": 60, "min_inserts": -1},
    {"dialog_ids": "insert_1", "every_seconds": 60, "min_inserts": 3, "max_inserts": 2},
    {"dialog_ids": "insert_1", "every_seconds": 60, "align": "sometimes"},
    {"dialog_ids": "insert_1", "every_seconds": 60, "every_dialogs": 2},
    {"dialog_ids": "insert_1", "every_dialogs": 0},
    {"dialog_ids": "insert_1", "every_dialogs": 1.5},
])
def test_invalid_arguments_raise(kwargs):
    with pytest.raises(ValueError):
        PeriodicInsert(**kwargs)


# --- every_dialogs ---------------------------------------------------------

def ids(ran):
    return [d for _, d in ran]


def test_every_dialogs_inserts_after_every_n_dialogs_of_the_slot(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=6, count_max=6),
                         periodic=PeriodicInsert(["insert_1", "insert_2"], every_dialogs=2))

    ran = run([slot], context, clock)

    # Nothing after step_6: the slot is done, and inserts only go between its dialogs.
    assert ids(ran) == ["step_1", "step_2", "insert_1", "step_3", "step_4", "insert_2", "step_5", "step_6"]


def test_every_dialogs_with_first_after(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=5, count_max=5),
                         periodic=PeriodicInsert("insert_1", every_dialogs=2, first_after=1))

    ran = run([slot], context, clock)

    assert ids(ran) == ["step_1", "insert_1", "step_2", "step_3", "insert_1", "step_4", "step_5"]


def test_every_dialogs_min_inserts_runs_missing_ones_at_the_end_of_the_slot(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=3, count_max=3),
                         periodic=PeriodicInsert("insert_1", every_dialogs=2, min_inserts=2))

    ran = run([slot], context, clock)

    assert ids(ran) == ["step_1", "step_2", "insert_1", "step_3", "insert_1"]


def test_exclude_types_are_not_counted(clock):
    greeting = FunctionalDialog(dialog_id="greeting", moves=[], type="greeting")
    agenda = ["greeting", NarrativeSlot(thread="main", bounds=SlotBounds(count_min=2, count_max=2))]

    counted_all = run(agenda, AgendaContext(registry=make_registry(greeting)), clock,
                      inserts=[PeriodicInsert("insert_1", every_dialogs=1)])
    without_functional = run(agenda, AgendaContext(registry=make_registry(greeting)), clock,
                             inserts=[PeriodicInsert("insert_1", every_dialogs=1, exclude_types=["functional"])])

    assert ids(counted_all) == ["greeting", "insert_1", "step_1", "insert_1", "step_2"]
    assert ids(without_functional) == ["greeting", "step_1", "insert_1", "step_2"]


# --- agenda scope ----------------------------------------------------------

def mixed_agenda():
    """Two short slots after each other: three steps, then three story parts."""
    return [NarrativeSlot(thread="main", bounds=SlotBounds(count_min=3, count_max=3)),
            NarrativeSlot(thread="story", bounds=SlotBounds(count_min=3, count_max=3))]


def story_dialogs():
    return [NarrativeDialog(dialog_id=f"story_{i}", moves=[], thread="story", position=i) for i in range(1, 4)]


def test_agenda_insert_by_time_runs_across_slots(clock):
    context = AgendaContext(registry=make_registry(*story_dialogs()))

    ran = run(mixed_agenda(), context, clock, inserts=[PeriodicInsert(["insert_1", "insert_2"], every_seconds=60)])

    # The clock keeps running from one slot into the next (145 s is the gap between them).
    assert inserts(ran) == [(90, "insert_1"), (145, "insert_2"), (200, "insert_1"), (255, "insert_2")]
    assert [d for d in ids(ran) if not d.startswith("insert_")] == [
        "step_1", "step_2", "step_3", "story_1", "story_2", "story_3"]


def test_agenda_insert_by_dialogs_counts_across_slots(clock):
    context = AgendaContext(registry=make_registry(*story_dialogs()))

    ran = run(mixed_agenda(), context, clock, inserts=[{"dialog_id": "insert_1", "every_dialogs": 2}])

    assert ids(ran) == ["step_1", "step_2", "insert_1", "step_3", "story_1", "insert_1", "story_2", "story_3"]


def test_agenda_insert_start_after_and_stop_before(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=6, count_max=6))
    insert = PeriodicInsert("insert_1", every_dialogs=1, start_after="step_2", stop_before="step_5")

    ran = run([slot], context, clock, inserts=[insert])

    assert ids(ran) == ["step_1", "step_2", "step_3", "insert_1", "step_4", "step_5", "step_6"]


def test_agenda_insert_min_inserts_are_made_up_at_stop_before(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=4, count_max=4))
    insert = PeriodicInsert(["insert_1", "insert_2"], every_seconds=1000, min_inserts=2, stop_before="step_3")

    ran = run([slot], context, clock, inserts=[insert])

    assert ids(ran) == ["step_1", "step_2", "insert_1", "insert_2", "step_3", "step_4"]


def test_agenda_insert_min_inserts_are_made_up_at_the_end_of_the_agenda(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=2, count_max=2))

    ran = run([slot], context, clock, inserts=[PeriodicInsert("insert_1", every_seconds=1000, min_inserts=1)])

    assert ids(ran) == ["step_1", "step_2", "insert_1"]


def test_agenda_insert_that_never_starts_makes_up_nothing(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=2, count_max=2))
    insert = PeriodicInsert("insert_1", every_seconds=10, min_inserts=2, start_after="not_on_the_agenda")

    ran = run([slot], context, clock, inserts=[insert])

    assert ids(ran) == ["step_1", "step_2"]


def test_one_insert_per_gap_with_the_slot_insert_first(clock):
    context = AgendaContext(registry=make_registry())
    slot = NarrativeSlot(thread="main", bounds=SlotBounds(count_min=4, count_max=4),
                         periodic=PeriodicInsert("insert_1", every_dialogs=2))

    ran = run([slot], context, clock, inserts=[PeriodicInsert("insert_2", every_dialogs=1)])

    # After step_2 both are due: the slot's insert runs, the agenda insert waits for the next gap.
    assert ids(ran) == ["step_1", "insert_2", "step_2", "insert_1", "step_3", "insert_2", "step_4"]


def test_from_dict_rejects_unknown_fields():
    with pytest.raises(ValueError, match="interval"):
        PeriodicInsert.from_dict({"dialog_id": "insert_1", "interval": 60})


def test_from_dict_round_trips_through_to_dict():
    insert = PeriodicInsert(["insert_1", "insert_2"], every_dialogs=3, first_after=1, exclude_types="functional",
                            start_after="greeting", stop_before="farewell", min_inserts=1, max_inserts=5)

    assert PeriodicInsert.from_dict(insert.to_dict()).to_dict() == insert.to_dict()
