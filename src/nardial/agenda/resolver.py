from collections import deque
from dataclasses import dataclass
from time import monotonic
from typing import Any, Dict, Iterable, Iterator, Optional, Tuple, Union

from nardial.agenda.items import AgendaContext, AgendaItem, coerce_agenda_item
from nardial.agenda.slot_bounds import SlotBounds
from nardial.mini_dialogs import MiniDialog


@dataclass
class SlotProgress:
    """How far an agenda item already got before the session was stopped (used to resume).

    ``count`` is how many dialogs from the item already finished (an interrupted dialog does not
    count, so it can run again), ``elapsed`` how many seconds were already spent in it.
    """
    count: int = 0
    elapsed: float = 0.0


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


def iter_agenda(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                context: AgendaContext,
                start_index: int = 0,
                progress: Optional[Dict[int, SlotProgress]] = None) -> Iterator[Tuple[int, MiniDialog]]:
    """Like `resolve_agenda`, but yields ``(agenda_index, dialog)`` pairs.

    ``agenda_index`` is the position in ``items`` of the item the dialog came from. To resume a
    stopped session, pass ``start_index`` (items before it are skipped) and ``progress`` for the
    item that was interrupted: an item without bounds is done once its dialog finished
    (``count >= 1``) and runs again otherwise, and a slot only continues if it still has
    count/time left, with its timer already advanced by ``progress.elapsed``.
    """
    agenda = [coerce_agenda_item(item) for item in items]
    progress = progress or {}
    run_counts: Dict[int, int] = {}
    start_times: Dict[int, float] = {}

    queue = deque()
    for index in range(max(start_index, 0), len(agenda)):
        if index in progress:
            bounds = getattr(agenda[index], "bounds", None)
            done = progress[index]
            if bounds is None:
                if done.count >= 1:
                    continue
            elif not _should_repeat(bounds, done.count, done.elapsed):
                continue
            else:
                run_counts[index] = done.count
                start_times[index] = monotonic() - done.elapsed
        queue.append(index)

    while queue:
        index = queue.popleft()
        item = agenda[index]
        dialog = item.resolve(context)
        if dialog is None:
            continue

        bounds = getattr(item, "bounds", None)
        if bounds is None:
            yield index, dialog
            continue

        if index not in start_times:
            start_times[index] = monotonic()
        run_counts[index] = run_counts.get(index, 0) + 1

        yield index, dialog

        if _should_repeat(bounds, run_counts[index], monotonic() - start_times[index]):
            queue.appendleft(index)


def resolve_agenda(items: Iterable[Union[str, Dict[str, Any], AgendaItem]],
                   context: AgendaContext) -> Iterator[MiniDialog]:
    """Yield dialogs from `items` in order, respecting each item's `SlotBounds`.

    A deque-based generator. Items with no `bounds` attribute (`DialogRef`,
    `LLMDialogRef`) always resolve at most once. Items with `bounds` are
    re-queued (`appendleft`) until `count_max`/`duration_max` is hit (hard
    ceilings, checked first) or both the `count_min`/`duration_min` floors
    are met. Per-item run-count/start-time live in local dicts keyed by the
    item's agenda position rather than on the `AgendaItem` instances
    themselves, which keeps those instances effectively immutable. A `None`
    resolution is skipped and never re-queued, regardless of bounds.

    The caller is expected to call `context.mark_completed(dialog.dialog_id)`
    between yields (e.g. after actually running the dialog) so a re-queued
    item sees updated eligibility on its next resolve.

    See `iter_agenda` for the agenda position of each dialog and for resuming.
    """
    for _, dialog in iter_agenda(items, context):
        yield dialog
