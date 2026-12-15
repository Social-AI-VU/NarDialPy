from nardial.agenda.items import AgendaContext, NarrativeSlot
from nardial.agenda.resolver import SlotProgress, iter_agenda, resolve_agenda
from nardial.agenda.slot_bounds import SlotBounds
from nardial.dialog_registry import DialogRegistry
from nardial.mini_dialogs import FunctionalDialog, NarrativeDialog


def make_functional(dialog_id, functional_type="greeting"):
    return FunctionalDialog(dialog_id=dialog_id, moves=[], type=functional_type)


def make_narrative(dialog_id, thread, position):
    return NarrativeDialog(dialog_id=dialog_id, moves=[], thread=thread, position=position)


def test_resolve_agenda_flat_string_list_yields_in_order():
    greeting = make_functional("greeting_1", functional_type="greeting")
    farewell = make_functional("farewell_1", functional_type="farewell")
    registry = DialogRegistry.build([greeting, farewell])
    context = AgendaContext(registry=registry)

    results = list(resolve_agenda(["greeting_1", "farewell_1"], context))

    assert results == [greeting, farewell]


def test_resolve_agenda_requeues_slot_until_count_min_met():
    step1 = make_narrative("thread_a_step_1", thread="thread_a", position=1)
    step2 = make_narrative("thread_a_step_2", thread="thread_a", position=2)
    registry = DialogRegistry.build([step1, step2])
    context = AgendaContext(registry=registry)

    slot = NarrativeSlot(thread="thread_a", bounds=SlotBounds(count_min=2, count_max=2))
    gen = resolve_agenda([slot], context)

    first = next(gen)
    assert first is step1
    # Second resolve only reflects the new state once mark_completed() runs.
    context.mark_completed(first.dialog_id)

    second = next(gen)
    assert second is step2
    context.mark_completed(second.dialog_id)

    results_rest = list(gen)
    assert results_rest == []


def test_resolve_agenda_none_resolving_items_are_skipped_not_requeued():
    step1 = make_narrative("thread_a_step_1", thread="thread_a", position=1)
    registry = DialogRegistry.build([step1])
    context = AgendaContext(registry=registry)

    missing_slot = NarrativeSlot(thread="does_not_exist")

    results = list(resolve_agenda([missing_slot, "thread_a_step_1"], context))

    assert results == [step1]


def test_resolve_agenda_duration_max_hard_stops_even_with_count_min_unmet(monkeypatch):
    step1 = make_narrative("thread_a_step_1", thread="thread_a", position=1)
    registry = DialogRegistry.build([step1])
    context = AgendaContext(registry=registry)

    clock = iter([0.0, 5.0])
    monkeypatch.setattr("nardial.agenda.resolver.monotonic", lambda: next(clock))

    slot = NarrativeSlot(thread="thread_a", bounds=SlotBounds(count_min=5, count_max=None, duration_max=1.0))

    results = list(resolve_agenda([slot], context))

    assert results == [step1]


def test_iter_agenda_yields_the_agenda_index_of_each_dialog():
    greeting = make_functional("greeting_1", functional_type="greeting")
    step1 = make_narrative("thread_a_step_1", thread="thread_a", position=1)
    registry = DialogRegistry.build([greeting, step1])
    context = AgendaContext(registry=registry)

    results = list(iter_agenda(["greeting_1", NarrativeSlot(thread="thread_a")], context))

    assert results == [(0, greeting), (1, step1)]


def test_iter_agenda_start_index_skips_earlier_items():
    greeting = make_functional("greeting_1", functional_type="greeting")
    farewell = make_functional("farewell_1", functional_type="farewell")
    registry = DialogRegistry.build([greeting, farewell])
    context = AgendaContext(registry=registry)

    results = list(iter_agenda(["greeting_1", "farewell_1"], context, start_index=1))

    assert results == [(1, farewell)]


def test_iter_agenda_progress_continues_a_slot_with_its_remaining_count():
    steps = [make_narrative(f"step_{i}", thread="thread_a", position=i) for i in (1, 2, 3)]
    registry = DialogRegistry.build(steps)
    context = AgendaContext(registry=registry)
    context.mark_completed("step_1")  # ran before the stop

    slot = NarrativeSlot(thread="thread_a", bounds=SlotBounds(count_min=2, count_max=2))
    gen = iter_agenda([slot], context, progress={0: SlotProgress(count=1)})

    assert next(gen) == (0, steps[1])
    context.mark_completed("step_2")
    assert list(gen) == []  # 1 before the stop + 1 now = count_max


def test_iter_agenda_progress_continues_a_timed_slot_with_its_remaining_time(monkeypatch):
    step1 = make_narrative("step_1", thread="thread_a", position=1)
    step2 = make_narrative("step_2", thread="thread_a", position=2)
    registry = DialogRegistry.build([step1, step2])
    context = AgendaContext(registry=registry)

    clock = iter([100.0, 125.0])  # timer set at 100 - 40 = 60; after one dialog 65s have passed
    monkeypatch.setattr("nardial.agenda.resolver.monotonic", lambda: next(clock))
    bounds = SlotBounds(count_min=None, count_max=None, duration_min=60, duration_max=60)

    results = list(iter_agenda([NarrativeSlot(thread="thread_a", bounds=bounds)], context,
                               progress={0: SlotProgress(count=1, elapsed=40)}))

    assert results == [(0, step1)]


def test_iter_agenda_progress_skips_finished_slots_and_interrupted_fixed_dialogs():
    greeting = make_functional("greeting_1", functional_type="greeting")
    step1 = make_narrative("step_1", thread="thread_a", position=1)
    farewell = make_functional("farewell_1", functional_type="farewell")
    registry = DialogRegistry.build([greeting, step1, farewell])
    context = AgendaContext(registry=registry)
    bounds = SlotBounds(count_min=None, count_max=None, duration_min=60, duration_max=60)
    agenda = ["greeting_1", NarrativeSlot(thread="thread_a", bounds=bounds), "farewell_1"]

    # Time is up for the slot: it does not resolve again.
    assert list(iter_agenda(agenda, context, start_index=1, progress={1: SlotProgress(1, 61)})) == [(2, farewell)]
    # A fixed dialog that finished before the stop is done...
    agenda[1] = NarrativeSlot(thread="thread_a")
    assert list(iter_agenda(agenda, context, start_index=0, progress={0: SlotProgress(1, 5)})) == [(1, step1), (2, farewell)]
    # ...one that was interrupted (0 finished) runs again.
    assert list(iter_agenda(agenda, context, start_index=0, progress={0: SlotProgress(0, 5)}))[0] == (0, greeting)
