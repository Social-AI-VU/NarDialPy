import logging
from collections import deque
from time import monotonic
from typing import Any, Dict, Generator, Iterable, Iterator, List, Optional, Union

from nardial.agenda.items import AgendaContext, AgendaItem, coerce_agenda_item
from nardial.agenda.periodic import AgendaInsert, InsertState, PeriodicInsert
from nardial.mini_dialogs import MiniDialog

logger = logging.getLogger(__name__)


def resolve_agenda(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                    context: AgendaContext,
                    inserts: Optional[Iterable[Union[PeriodicInsert, Dict[str, Any]]]] = None) -> Iterator[MiniDialog]:
    """Yield dialogs from `items` in order, respecting each item's `SlotBounds`.

    A deque-based generator. Items with no `bounds` attribute (`DialogRef`,
    `LLMDialogRef`) always resolve at most once. Items with `bounds` are
    re-queued (`appendleft`) until `count_max`/`duration_max` is hit (hard
    ceilings, checked first) or both the `count_min`/`duration_min` floors
    are met. Per-item run-count/start-time live in local dicts keyed by
    `id(item)` rather than on the `AgendaItem` instances themselves, which
    keeps those instances effectively immutable. A `None` resolution is
    skipped and never re-queued, regardless of bounds.

    Periodic inserts (see `PeriodicInsert`) are yielded between dialogs:
    those of an item with bounds and a `periodic` option span that item,
    those in `inserts` span the whole agenda. At most one insert runs per
    gap (the item's own first), inserts never come back to back, and they
    are never counted as dialogs. When a period ends with fewer inserts than
    its `min_inserts`, the missing ones are yielded first. All their state is
    local to this pass, like run counts and start times.

    The caller is expected to call `context.mark_completed(dialog.dialog_id)`
    between yields (e.g. after actually running the dialog) so a re-queued
    item sees updated eligibility on its next resolve.
    """
    queue = deque(coerce_agenda_item(item) for item in items)
    run_counts: Dict[int, int] = {}
    start_times: Dict[int, float] = {}
    slot_states: Dict[int, InsertState] = {}
    agenda_inserts = [AgendaInsert(PeriodicInsert.coerce(config)) for config in (inserts or [])]
    for agenda_insert in agenda_inserts:
        if agenda_insert.config.start_after is None:
            agenda_insert.start(monotonic())
    last_was_insert = False

    while queue:
        item = queue.popleft()
        bounds = getattr(item, "bounds", None)
        key = id(item)

        state = None
        periodic = getattr(item, "periodic", None)
        if bounds is not None and periodic is not None:
            if key not in slot_states:
                if periodic.start_after is not None or periodic.stop_before is not None:
                    logger.warning("PeriodicInsert: start_after/stop_before only apply to agenda-wide inserts")
                slot_states[key] = InsertState(periodic, start=monotonic())
            state = slot_states[key]

        dialog = None
        if state is not None and not last_was_insert and state.due(monotonic()):
            dialog = state.take(context, monotonic())

        if dialog is not None:
            # The item's own insert, instead of one of its dialogs.
            if key not in start_times:
                start_times[key] = monotonic()
            yield dialog
            state.insert_finished(monotonic())
            last_was_insert = True
        else:
            dialog = item.resolve(context)
            if dialog is None:
                if state is not None and key in start_times:
                    if (yield from _remaining(state, context)):
                        last_was_insert = True
                continue

            # Agenda-wide inserts come in the gap before this dialog.
            if (yield from _agenda_gap(agenda_inserts, dialog, context, last_was_insert)):
                last_was_insert = True

            if bounds is not None:
                if key not in start_times:
                    start_times[key] = monotonic()
                run_counts[key] = run_counts.get(key, 0) + 1
            yield dialog
            last_was_insert = False
            if state is not None:
                state.dialog_finished(dialog)
            if agenda_inserts:
                now = monotonic()
                for agenda_insert in agenda_inserts:
                    agenda_insert.dialog_finished(dialog, now)

        if bounds is None:
            continue

        count = run_counts.get(key, 0)
        elapsed = monotonic() - start_times[key]

        count_max_reached = bounds.count_max is not None and count >= bounds.count_max
        duration_max_reached = bounds.duration_max is not None and elapsed >= bounds.duration_max
        count_min_met = bounds.count_min is None or count >= bounds.count_min
        duration_min_met = bounds.duration_min is None or elapsed >= bounds.duration_min
        if not (count_max_reached or duration_max_reached) and not (count_min_met and duration_min_met):
            queue.appendleft(item)
        elif state is not None:
            # The item is done: make up any inserts still needed for min_inserts.
            if (yield from _remaining(state, context)):
                last_was_insert = True

    # The agenda is done: make up agenda-wide inserts that are still running.
    for agenda_insert in agenda_inserts:
        if agenda_insert.active:
            yield from _remaining(agenda_insert.state, context)


def _remaining(state: InsertState, context) -> Generator[MiniDialog, None, bool]:
    """Yield the inserts still needed for `min_inserts`; return whether there were any."""
    any_yielded = False
    for dialog in state.remaining_inserts(context):
        any_yielded = True
        yield dialog
    return any_yielded


def _agenda_gap(agenda_inserts: List[AgendaInsert], next_dialog: MiniDialog, context,
                last_was_insert: bool) -> Generator[MiniDialog, None, bool]:
    """Handle agenda-wide inserts in the gap before `next_dialog`; return whether any ran."""
    if not agenda_inserts:
        return False
    ran = False
    for agenda_insert in agenda_inserts:
        if agenda_insert.active and agenda_insert.config.stop_before == next_dialog.dialog_id:
            if (yield from _remaining(agenda_insert.state, context)):
                ran = True
            agenda_insert.stopped = True
    if ran or last_was_insert:
        return ran

    now = monotonic()
    for agenda_insert in agenda_inserts:
        if agenda_insert.active and agenda_insert.state.due(now):
            dialog = agenda_insert.state.take(context, now)
            if dialog is not None:
                yield dialog
                agenda_insert.state.insert_finished(monotonic())
                return True
    return False
