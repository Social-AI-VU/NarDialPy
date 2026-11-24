import logging

import pytest

from nardial.agenda.items import AgendaContext, NarrativeSlot, PeriodicSlot, coerce_agenda_item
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
    monkeypatch.setattr("nardial.agenda.items.monotonic", fake)
    monkeypatch.setattr("nardial.agenda.resolver.monotonic", fake)
    return fake


def make_registry(*extra, steps=30):
    sums = [NarrativeDialog(dialog_id=f"sum_{i}", moves=[], thread="math", position=i) for i in range(1, steps + 1)]
    checkins = [FunctionalDialog(dialog_id=f"checkin_{i}", moves=[], type="checkin") for i in (1, 2)]
    return DialogRegistry.build(sums + checkins + list(extra))


def run(agenda, context, clock, sum_seconds=45.0, insert_seconds=10.0):
    """Run the agenda like SessionManager does, advancing the fake clock per dialog."""
    ran = []
    for dialog in resolve_agenda(agenda, context):
        ran.append((clock.now, dialog.dialog_id))
        context.mark_completed(dialog.dialog_id)
        clock.now += insert_seconds if dialog.dialog_id.startswith("checkin") else sum_seconds
    return ran


def inserts(ran):
    return [(t, d) for t, d in ran if d.startswith("checkin")]


def math_block(seconds=300, **bounds):
    return NarrativeSlot(thread="math", bounds=SlotBounds(
        count_min=bounds.get("count_min", 1), count_max=bounds.get("count_max"),
        duration_min=seconds, duration_max=seconds))


def test_inserts_every_interval_between_dialogs(clock):
    context = AgendaContext(registry=make_registry())
    slot = PeriodicSlot(math_block(300), dialog_ids=["checkin_1", "checkin_2"], interval=60)

    ran = run([slot], context, clock)

    # Sums take 45 s and check-ins 10 s, so each check-in comes at the first gap
    # after 60, 120, 180 and 240 s, rotating through the two dialogs.
    assert inserts(ran) == [(90, "checkin_1"), (145, "checkin_2"), (200, "checkin_1"), (255, "checkin_2")]
    assert ran[-1][0] < 300


def test_inserts_do_not_count_toward_count_bounds(clock):
    context = AgendaContext(registry=make_registry())
    inner = NarrativeSlot(thread="math", bounds=SlotBounds(count_min=3, count_max=3))
    slot = PeriodicSlot(inner, dialog_ids="checkin_1", interval=10)

    ran = run([slot], context, clock, sum_seconds=15, insert_seconds=1)

    assert [d for _, d in ran if d.startswith("sum")] == ["sum_1", "sum_2", "sum_3"]
    assert len(inserts(ran)) == 2


def test_missed_inserts_are_skipped_not_stacked(clock):
    context = AgendaContext(registry=make_registry())
    slot = PeriodicSlot(math_block(400), dialog_ids="checkin_1", interval=60)

    ran = run([slot], context, clock, sum_seconds=200)

    # The first sum covers the 60, 120 and 180 s check-ins: only one is held.
    assert inserts(ran) == [(200, "checkin_1")]


def test_spacing_waits_interval_after_each_insert(clock):
    context = AgendaContext(registry=make_registry())
    slot = PeriodicSlot(math_block(300), dialog_ids="checkin_1", interval=60, align="spacing")

    ran = run([slot], context, clock, sum_seconds=45, insert_seconds=30)

    # Insert at 90 ends at 120, so the next is due at 180 (first gap: 210).
    assert [t for t, _ in inserts(ran)][:2] == [90, 210]


def test_first_after_and_max_inserts(clock):
    context = AgendaContext(registry=make_registry())
    slot = PeriodicSlot(math_block(300), dialog_ids="checkin_1", interval=60, first_after=0, max_inserts=2)

    ran = run([slot], context, clock)

    assert ran[0] == (0, "checkin_1")
    assert len(inserts(ran)) == 2


def test_missing_or_ineligible_insert_is_skipped(clock, caplog):
    seen_chitchat = ChitchatDialog(dialog_id="seen_chitchat", moves=[])
    context = AgendaContext(registry=make_registry(seen_chitchat), completed_ids=["seen_chitchat"])
    slot = PeriodicSlot(math_block(200), dialog_ids=["does_not_exist", "seen_chitchat", "checkin_1"], interval=60)

    with caplog.at_level(logging.WARNING):
        ran = run([slot], context, clock)

    assert "does_not_exist" in caplog.text
    assert "seen_chitchat" in caplog.text
    assert inserts(ran) == [(180, "checkin_1")]


def test_new_context_restarts_the_timer(clock):
    slot = PeriodicSlot(math_block(150), dialog_ids="checkin_1", interval=60)

    first = run([slot], AgendaContext(registry=make_registry()), clock)
    clock.now += 1000
    second = run([slot], AgendaContext(registry=make_registry()), clock)

    start = second[0][0]
    assert [t for t, _ in inserts(first)] == [90, 145]
    assert [t - start for t, _ in inserts(second)] == [90, 145]


def test_coerce_periodic_slot_from_dict():
    item = coerce_agenda_item({
        "type": "periodic_slot",
        "inner": {"type": "narrative_slot", "thread": "math", "bounds": {"duration_max": 300}},
        "dialog_id": "checkin_1",
        "interval": 60,
        "max_inserts": 4,
        "align": "spacing",
    })

    assert isinstance(item, PeriodicSlot)
    assert isinstance(item.inner, NarrativeSlot)
    assert item.bounds is item.inner.bounds
    assert item.dialog_ids == ["checkin_1"]
    assert (item.interval, item.first_after, item.max_inserts, item.align) == (60, 60, 4, "spacing")


@pytest.mark.parametrize("kwargs", [
    {"dialog_ids": [], "interval": 60},
    {"dialog_ids": "checkin_1", "interval": 0},
    {"dialog_ids": "checkin_1", "interval": 60, "first_after": -1},
    {"dialog_ids": "checkin_1", "interval": 60, "max_inserts": -1},
    {"dialog_ids": "checkin_1", "interval": 60, "align": "sometimes"},
])
def test_invalid_arguments_raise(kwargs):
    with pytest.raises(ValueError):
        PeriodicSlot(NarrativeSlot(thread="math"), **kwargs)
