import logging
from collections import deque
from dataclasses import dataclass
from time import monotonic
from typing import Any, Dict, Generator, Iterable, Iterator, List, NamedTuple, Optional, Tuple, Union

from nardial.agenda.items import AgendaContext, AgendaItem, coerce_agenda_item
from nardial.agenda.periodic import AgendaInsert, InsertProgress, InsertState, PeriodicInsert
from nardial.agenda.slot_bounds import SlotBounds
from nardial.mini_dialogs import MiniDialog

logger = logging.getLogger(__name__)

# `AgendaStep.inserted_by` for a dialog inserted by a slot's own `periodic` option.
INSERTED_BY_SLOT = "slot"


def inserted_by_agenda(position: int) -> str:
    """`AgendaStep.inserted_by` for the agenda-wide insert at `position` in the `inserts` list."""
    return f"agenda:{position}"


class AgendaStep(NamedTuple):
    """One dialog to run, and where it came from.

    ``inserted_by`` is ``None`` for a dialog of the agenda itself; for a periodic insert it names
    the insert (`INSERTED_BY_SLOT` or `inserted_by_agenda()`).
    """
    agenda_index: int
    dialog: MiniDialog
    inserted_by: Optional[str] = None


@dataclass
class SlotProgress:
    """How far an agenda item already got before the session was stopped (used to resume).

    ``count`` is how many dialogs from the item already finished (an interrupted dialog does not
    count, so it can run again; periodic inserts never count), ``elapsed`` how many seconds were
    already spent in it, ``insert`` how far the item's own periodic insert got, if it has one.
    """
    count: int = 0
    elapsed: float = 0.0
    insert: Optional[InsertProgress] = None


def _should_repeat(bounds: SlotBounds, count: int, elapsed: float) -> bool:
    """Whether a slot that ran ``count`` dialogs in ``elapsed`` seconds resolves another dialog.

    ``count_max``/``duration_max`` are hard ceilings, checked first; otherwise the slot repeats
    until both the ``count_min`` and ``duration_min`` floors are met.
    """
    count_max_reached = bounds.count_max is not None and count >= bounds.count_max
    duration_max_reached = bounds.duration_max is not None and elapsed >= bounds.duration_max
    if count_max_reached or duration_max_reached:
        return False
    count_min_met = bounds.count_min is None or count >= bounds.count_min
    duration_min_met = bounds.duration_min is None or elapsed >= bounds.duration_min
    return not (count_min_met and duration_min_met)


def iter_agenda_steps(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                      context: AgendaContext,
                      inserts: Optional[Iterable[Union[PeriodicInsert, Dict[str, Any]]]] = None,
                      start_index: int = 0,
                      progress: Optional[Dict[int, SlotProgress]] = None,
                      insert_progress: Optional[Dict[int, InsertProgress]] = None,
                      after_insert: bool = False) -> Iterator[AgendaStep]:
    """Like `resolve_agenda`, but yields an `AgendaStep` for each dialog.

    ``agenda_index`` is the position in ``items`` of the item the dialog came from. A periodic
    insert gets the index of the item it ran in (an agenda-wide insert between two items: the
    first of the two).

    To resume a stopped session, pass ``start_index`` (items before it are skipped) and
    ``progress`` for the item that was interrupted: an item without bounds is done once its dialog
    finished (``count >= 1``) and runs again otherwise, and a slot only continues if it still has
    count/time left, with its timer already advanced by ``progress.elapsed``. ``insert_progress``
    does the same for the agenda-wide inserts, by position in ``inserts``, and ``after_insert``
    says that the last dialog before the stop was an insert, so that no other one follows it.
    """
    agenda = [coerce_agenda_item(item) for item in items]
    progress = progress or {}
    insert_progress = insert_progress or {}
    run_counts: Dict[int, int] = {}
    start_times: Dict[int, float] = {}
    slot_states: Dict[int, InsertState] = {}
    # Slots that were already done when the session stopped, except for inserts to make up.
    only_make_up = set()

    queue = deque()
    for index in range(max(start_index, 0), len(agenda)):
        if index in progress:
            bounds = getattr(agenda[index], "bounds", None)
            done = progress[index]
            if bounds is None:
                if done.count >= 1:
                    continue
            elif not _should_repeat(bounds, done.count, done.elapsed):
                if done.insert is None:
                    continue
                only_make_up.add(index)
            else:
                run_counts[index] = done.count
                start_times[index] = monotonic() - done.elapsed
        queue.append(index)

    agenda_inserts = [AgendaInsert(PeriodicInsert.coerce(config), inserted_by_agenda(position))
                      for position, config in enumerate(inserts or [])]
    for position, agenda_insert in enumerate(agenda_inserts):
        if position in insert_progress:
            agenda_insert.restore(insert_progress[position], monotonic())
        elif agenda_insert.config.start_after is None:
            agenda_insert.start(monotonic())

    last_was_insert = after_insert
    last_index = start_index if start_index in progress else None

    while queue:
        index = queue.popleft()
        item = agenda[index]
        bounds = getattr(item, "bounds", None)

        state = None
        periodic = getattr(item, "periodic", None)
        if bounds is not None and periodic is not None:
            if index not in slot_states:
                if periodic.start_after is not None or periodic.stop_before is not None:
                    logger.warning("PeriodicInsert: start_after/stop_before only apply to agenda-wide inserts")
                saved = progress[index].insert if index in progress else None
                slot_states[index] = InsertState(periodic, start=monotonic(), progress=saved)
            state = slot_states[index]

        if index in only_make_up:
            if state is not None and (yield from _make_up(state, context, index, INSERTED_BY_SLOT)):
                last_was_insert = True
            last_index = index
            continue

        dialog = None
        if state is not None and not last_was_insert and state.due(monotonic()):
            dialog = state.take(context, monotonic())

        if dialog is not None:
            # The item's own insert, instead of one of its dialogs.
            if index not in start_times:
                start_times[index] = monotonic()
            yield AgendaStep(index, dialog, INSERTED_BY_SLOT)
            state.insert_finished(monotonic())
            last_was_insert = True
        else:
            dialog = item.resolve(context)
            if dialog is None:
                if state is not None and index in start_times:
                    if (yield from _make_up(state, context, index, INSERTED_BY_SLOT)):
                        last_was_insert = True
                continue

            # Agenda-wide inserts come in the gap before this dialog.
            gap_index = index if last_index is None else last_index
            if (yield from _agenda_gap(agenda_inserts, dialog, context, gap_index, last_was_insert)):
                last_was_insert = True

            if bounds is not None:
                if index not in start_times:
                    start_times[index] = monotonic()
                run_counts[index] = run_counts.get(index, 0) + 1
            yield AgendaStep(index, dialog)
            last_was_insert = False
            if state is not None:
                state.dialog_finished(dialog)
            if agenda_inserts:
                now = monotonic()
                for agenda_insert in agenda_inserts:
                    agenda_insert.dialog_finished(dialog, now)
        last_index = index

        if bounds is None:
            continue

        # A slot that only ran an insert so far still has to run its first dialog.
        count = run_counts.get(index, 0)
        if count == 0 or _should_repeat(bounds, count, monotonic() - start_times[index]):
            queue.appendleft(index)
        elif state is not None:
            # The item is done: make up any inserts still needed for min_inserts.
            if (yield from _make_up(state, context, index, INSERTED_BY_SLOT)):
                last_was_insert = True

    # The agenda is done: make up agenda-wide inserts that are still running.
    for agenda_insert in agenda_inserts:
        if agenda_insert.active:
            end_index = last_index if last_index is not None else max(len(agenda) - 1, 0)
            yield from _make_up(agenda_insert.state, context, end_index, agenda_insert.name)


def iter_agenda(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                context: AgendaContext,
                start_index: int = 0,
                progress: Optional[Dict[int, SlotProgress]] = None) -> Iterator[Tuple[int, MiniDialog]]:
    """Like `resolve_agenda`, but yields ``(agenda_index, dialog)`` pairs.

    See `iter_agenda_steps` for ``start_index``/``progress`` (resuming a stopped session), and to
    tell periodic inserts from the agenda's own dialogs.
    """
    for step in iter_agenda_steps(items, context, start_index=start_index, progress=progress):
        yield step.agenda_index, step.dialog


def resolve_agenda(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                   context: AgendaContext,
                   inserts: Optional[Iterable[Union[PeriodicInsert, Dict[str, Any]]]] = None) -> Iterator[MiniDialog]:
    """Yield dialogs from `items` in order, respecting each item's `SlotBounds`.

    A deque-based generator. Items with no `bounds` attribute (`DialogRef`,
    `LLMDialogRef`) always resolve at most once. Items with `bounds` are
    re-queued (`appendleft`) until `count_max`/`duration_max` is hit (hard
    ceilings, checked first) or both the `count_min`/`duration_min` floors
    are met. Per-item run-count/start-time live in local dicts keyed by the
    item's agenda position rather than on the `AgendaItem` instances
    themselves, which keeps those instances effectively immutable. A `None`
    resolution is skipped and never re-queued, regardless of bounds.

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

    See `iter_agenda_steps` for the agenda position of each dialog, for
    telling inserts apart, and for resuming.
    """
    for step in iter_agenda_steps(items, context, inserts=inserts):
        yield step.dialog


def _make_up(state: InsertState, context, index: int, name: str) -> Generator[AgendaStep, None, bool]:
    """Yield the inserts still needed for `min_inserts`; return whether there were any."""
    any_yielded = False
    for dialog in state.remaining_inserts(context):
        any_yielded = True
        yield AgendaStep(index, dialog, name)
    return any_yielded


def _agenda_gap(agenda_inserts: List[AgendaInsert], next_dialog: MiniDialog, context, index: int,
                last_was_insert: bool) -> Generator[AgendaStep, None, bool]:
    """Handle agenda-wide inserts in the gap before `next_dialog`; return whether any ran."""
    if not agenda_inserts:
        return False
    ran = False
    for agenda_insert in agenda_inserts:
        if agenda_insert.active and agenda_insert.config.stop_before == next_dialog.dialog_id:
            if (yield from _make_up(agenda_insert.state, context, index, agenda_insert.name)):
                ran = True
            agenda_insert.stopped = True
    if ran or last_was_insert:
        return ran

    now = monotonic()
    for agenda_insert in agenda_inserts:
        if agenda_insert.active and agenda_insert.state.due(now):
            dialog = agenda_insert.state.take(context, now)
            if dialog is not None:
                yield AgendaStep(index, dialog, agenda_insert.name)
                agenda_insert.state.insert_finished(monotonic())
                return True
    return False
