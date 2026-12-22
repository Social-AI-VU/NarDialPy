import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Union

from nardial.eligibility import EligibilityPolicy, is_dialog_eligible

if TYPE_CHECKING:
    from nardial.mini_dialogs import MiniDialog

logger = logging.getLogger(__name__)


def _as_list(value: Union[str, List[str], None]) -> Optional[List[str]]:
    if value is None:
        return None
    return [value] if isinstance(value, str) else list(value)


class PeriodicInsert:
    """Inserts one of `dialog_ids` at a regular period, between two dialogs.

    The period is either time (`every_seconds`) or a number of dialogs
    (`every_dialogs`); give exactly one. It can span:

    - one repeating slot: set it as the slot's `periodic` option (e.g.
      `NarrativeSlot(..., periodic=PeriodicInsert("interlude", every_seconds=60))`,
      or `"periodic": {...}` in JSON). The clock starts with the slot's first
      dialog and only that slot's dialogs are counted.
    - the whole agenda: pass it in `SessionManager(inserts=[...])` (or
      `"inserts": [...]` in a session plan template). The period then runs
      across all agenda items, from the start of the agenda or from
      `start_after`, until `stop_before` or the end of the agenda.

    `resolve_agenda()` does the inserting: when an insert is due, the next id
    in `dialog_ids` (rotating) runs before the next dialog. A running dialog
    is never interrupted, so a time-based insert can come later than planned.
    Inserts are never counted as dialogs and never come back to back (at most
    one per gap; a slot's own insert goes first). They don't count towards a
    slot's `count_min`/`count_max`; their time does count towards
    `duration_min`/`duration_max`.

    - `first_after`: seconds (or dialogs) until the first insert; defaults to
      the period. `0` inserts before the first dialog.
    - `max_inserts`: stop inserting after this many inserts (no limit by default).
    - `min_inserts`: make sure at least this many inserts run. A time-based
      insert missed because a dialog ran long is then made up at the next gap
      instead of skipped, and when the period ends (the slot ends, the agenda
      reaches `stop_before`, or the agenda ends) with too few, the missing ones
      run right away (even past a slot's `duration_max`).
      `min_inserts=max_inserts=N` gives exactly N.
    - `align` (time-based only): `"schedule"` keeps a fixed rhythm counted from
      the start (60, 120, 180 s, ...; missed inserts are skipped unless
      `min_inserts` is set); `"spacing"` waits a full period after each insert
      has finished.
    - `exclude_types` (dialog-based only): dialogs whose type name
      (`TYPE_NAME`, e.g. `"functional"`) is in this list are not counted.
    - `start_after` / `stop_before` (agenda scope only): the dialog id after
      which the period starts, and the dialog id before which it stops.
    - `eligibility_policy`: checked for each insert instead of the dialog's
      own rules. Without it, inserting the same dialog more than once only
      works for dialog types without `ExcludeIfSeenRule` (e.g. functional).

    Dialogs reached through `go_to_dialog` are part of the dialog that jumped
    to them and are never counted separately. An insert that is missing or not
    eligible is skipped (with a warning): it counts as done for the period but
    not towards `min_inserts`/`max_inserts`.
    """

    ALIGN_OPTIONS = ("schedule", "spacing")

    def __init__(self, dialog_ids: Union[str, List[str]], every_seconds: Optional[float] = None,
                 every_dialogs: Optional[int] = None, first_after: Optional[float] = None,
                 min_inserts: Optional[int] = None, max_inserts: Optional[int] = None,
                 align: str = "schedule", exclude_types: Union[str, List[str], None] = None,
                 start_after: Optional[str] = None, stop_before: Optional[str] = None,
                 eligibility_policy: Optional[EligibilityPolicy] = None):
        self.dialog_ids = _as_list(dialog_ids) or []
        self.every_seconds = every_seconds
        self.every_dialogs = every_dialogs
        period = every_seconds if every_seconds is not None else every_dialogs
        self.first_after = period if first_after is None else first_after
        self.min_inserts = min_inserts
        self.max_inserts = max_inserts
        self.align = align
        self.exclude_types = _as_list(exclude_types)
        self.start_after = start_after
        self.stop_before = stop_before
        self.eligibility_policy = eligibility_policy

        errs = self.validate()
        if errs:
            raise ValueError("Invalid periodic insert: " + "; ".join(errs))

    @property
    def by_time(self) -> bool:
        return self.every_seconds is not None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PeriodicInsert":
        unknown = set(data) - {"dialog_ids", "dialog_id", "every_seconds", "every_dialogs", "first_after",
                               "min_inserts", "max_inserts", "align", "exclude_types", "start_after", "stop_before"}
        if unknown:
            raise ValueError(f"Invalid periodic insert: unknown field(s) {sorted(unknown)}")
        return cls(
            dialog_ids=data.get("dialog_ids") or data.get("dialog_id"),
            every_seconds=data.get("every_seconds"),
            every_dialogs=data.get("every_dialogs"),
            first_after=data.get("first_after"),
            min_inserts=data.get("min_inserts"),
            max_inserts=data.get("max_inserts"),
            align=data.get("align", "schedule"),
            exclude_types=data.get("exclude_types"),
            start_after=data.get("start_after"),
            stop_before=data.get("stop_before"),
        )

    @classmethod
    def coerce(cls, value: Union["PeriodicInsert", Dict[str, Any]]) -> "PeriodicInsert":
        return value if isinstance(value, PeriodicInsert) else cls.from_dict(value)

    def counts(self, dialog: Optional["MiniDialog"]) -> bool:
        """Whether `dialog` counts towards `every_dialogs`."""
        return not self.exclude_types or getattr(dialog, "TYPE_NAME", None) not in self.exclude_types

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dialog_ids": list(self.dialog_ids),
            "every_seconds": self.every_seconds,
            "every_dialogs": self.every_dialogs,
            "first_after": self.first_after,
            "min_inserts": self.min_inserts,
            "max_inserts": self.max_inserts,
            "align": self.align,
            "exclude_types": list(self.exclude_types) if self.exclude_types else None,
            "start_after": self.start_after,
            "stop_before": self.stop_before,
        }

    def validate(self) -> List[str]:
        errs: List[str] = []
        if not self.dialog_ids:
            errs.append("dialog_ids must name at least one dialog")
        if (self.every_seconds is None) == (self.every_dialogs is None):
            errs.append("give exactly one of every_seconds and every_dialogs")
        if self.every_seconds is not None and self.every_seconds <= 0:
            errs.append("every_seconds must be > 0")
        if self.every_dialogs is not None and (not isinstance(self.every_dialogs, int) or self.every_dialogs < 1):
            errs.append("every_dialogs must be a whole number >= 1")
        if self.first_after is not None and self.first_after < 0:
            errs.append("first_after must be >= 0")
        if self.min_inserts is not None and self.min_inserts < 0:
            errs.append("min_inserts must be >= 0")
        if self.max_inserts is not None and self.max_inserts < 0:
            errs.append("max_inserts must be >= 0")
        if (self.min_inserts is not None and self.max_inserts is not None
                and self.min_inserts > self.max_inserts):
            errs.append("min_inserts must be <= max_inserts")
        if self.align not in self.ALIGN_OPTIONS:
            errs.append(f"align must be one of {self.ALIGN_OPTIONS}, got {self.align!r}")
        return errs


@dataclass
class InsertProgress:
    """How far a periodic insert got before the session was stopped (used to resume).

    Times are in seconds the session was running since the period started (time between the stop
    and the resume is left out). An insert that was interrupted is not in here, so it runs again.
    """
    elapsed: float = 0.0
    dialogs: int = 0    # counted dialogs since the start or the last insert
    inserted: int = 0
    last_insert_start: Optional[float] = None
    last_insert_end: Optional[float] = None
    stopped: bool = False   # agenda-wide: `stop_before` was reached


class InsertState:
    """The run-time state of one `PeriodicInsert` during one `resolve_agenda()` pass.

    `progress` continues the period of a session that was stopped; without it, it starts at `start`.
    """

    def __init__(self, config: PeriodicInsert, start: float, progress: Optional[InsertProgress] = None):
        self.config = config
        if progress is not None:
            start -= progress.elapsed
        self.next_due = start + config.first_after if config.by_time else None
        self.dialogs = 0    # counted dialogs since the start or the last insert
        self.attempts = 0   # inserts tried, including skipped ones (drives the rotation)
        self.inserted = 0   # inserts that actually ran
        if progress is not None:
            self._restore(progress, start)

    def _restore(self, progress: InsertProgress, start: float) -> None:
        self.dialogs = progress.dialogs
        self.attempts = self.inserted = progress.inserted
        if not self.config.by_time or progress.last_insert_start is None:
            return
        period = self.config.every_seconds
        if self.config.align == "spacing":
            self.next_due = start + progress.last_insert_end + period
        elif self.config.min_inserts is not None:
            self.next_due += progress.inserted * period     # missed ones are still due
        else:
            while self.next_due <= start + progress.last_insert_start:
                self.next_due += period

    def due(self, now: float) -> bool:
        if self.config.max_inserts is not None and self.inserted >= self.config.max_inserts:
            return False
        if self.config.by_time:
            return now >= self.next_due
        needed = self.config.first_after if self.attempts == 0 else self.config.every_dialogs
        return self.dialogs >= needed

    def take(self, context, now: float) -> Optional["MiniDialog"]:
        """Move the period on and return the next dialog to insert (None when it can't run)."""
        if self.config.by_time:
            self._advance(now)
        else:
            self.dialogs = 0
        return self._take_next(context)

    def insert_finished(self, now: float) -> None:
        if self.config.by_time and self.config.align == "spacing":
            self.next_due = now + self.config.every_seconds

    def dialog_finished(self, dialog: "MiniDialog") -> None:
        if self.config.counts(dialog):
            self.dialogs += 1

    def remaining_inserts(self, context) -> Iterator["MiniDialog"]:
        """The inserts still needed to reach `min_inserts`, for when the period ends."""
        missing = self.config.min_inserts
        if missing is None:
            return
        failures = 0
        # Stop after a full round of dialog ids that can't run, so an id that
        # never qualifies doesn't loop forever.
        while self.inserted < missing and failures < len(self.config.dialog_ids):
            dialog = self._take_next(context)
            if dialog is None:
                failures += 1
                continue
            failures = 0
            yield dialog
        if self.inserted < missing:
            logger.warning("PeriodicInsert: only %d of the %d required inserts could run", self.inserted, missing)

    def _take_next(self, context) -> Optional["MiniDialog"]:
        dialog_id = self.config.dialog_ids[self.attempts % len(self.config.dialog_ids)]
        self.attempts += 1
        dialog = context.registry.get_by_id(dialog_id) if context.registry else None
        if dialog is None:
            logger.warning("PeriodicInsert: no dialog found for id %r, skipping this insert", dialog_id)
            return None
        if not is_dialog_eligible(dialog, context, self.config.eligibility_policy):
            logger.warning("PeriodicInsert: dialog %r is not eligible, skipping this insert", dialog_id)
            return None
        self.inserted += 1
        return dialog

    def _advance(self, now: float) -> None:
        period = self.config.every_seconds
        if self.config.align == "spacing":
            # Set again once the insert has finished; until then nothing else is due.
            self.next_due = now + period
            return
        self.next_due += period
        if self.config.min_inserts is not None:
            return  # catch up: a missed insert stays due and runs at the next gap
        while self.next_due <= now:
            self.next_due += period


class AgendaInsert:
    """An agenda-scope `PeriodicInsert`: active from the start (or `start_after`) until `stop_before`."""

    def __init__(self, config: PeriodicInsert, name: str = "agenda"):
        self.config = config
        self.name = name
        self.state: Optional[InsertState] = None
        self.stopped = False

    @property
    def active(self) -> bool:
        return self.state is not None and not self.stopped

    def start(self, now: float) -> None:
        if self.state is None and not self.stopped:
            self.state = InsertState(self.config, now)

    def restore(self, progress: InsertProgress, now: float) -> None:
        self.state = InsertState(self.config, now, progress)
        self.stopped = progress.stopped

    def dialog_finished(self, dialog: "MiniDialog", now: float) -> None:
        if self.active:
            self.state.dialog_finished(dialog)
        elif self.state is None and self.config.start_after == dialog.dialog_id:
            self.start(now)
