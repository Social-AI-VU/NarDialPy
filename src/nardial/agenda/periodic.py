import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from nardial.eligibility import EligibilityPolicy, is_dialog_eligible

if TYPE_CHECKING:
    from nardial.mini_dialogs import MiniDialog

logger = logging.getLogger(__name__)


class PeriodicInsert:
    """Inserts one of `dialog_ids` every `interval` seconds into a repeating agenda slot.

    Set it as the `periodic` option of a slot that has `bounds` (e.g.
    `NarrativeSlot(..., periodic=PeriodicInsert(["checkin"], interval=60))`,
    or `"periodic": {...}` in JSON). `resolve_agenda()` does the inserting:
    when the slot is asked for its next dialog and an insert is due, the next
    id in `dialog_ids` (rotating) runs instead. A running dialog is never
    interrupted, so an insert can come later than planned when a dialog runs
    long. Inserts do not count towards the slot's `count_min`/`count_max`;
    their time does count towards `duration_min`/`duration_max`.

    - `first_after`: seconds from the slot's first dialog until the first
      insert (defaults to `interval`).
    - `max_inserts`: stop inserting after this many inserts (no limit by default).
    - `align="schedule"` keeps inserts on a fixed rhythm counted from the
      start (60, 120, 180 s, ...; inserts missed because a dialog ran long
      are skipped, not stacked); `align="spacing"` waits `interval` seconds
      after each insert has finished instead.
    - `eligibility_policy`: checked for each insert instead of the dialog's
      own rules. Without it, inserting the same dialog more than once only
      works for dialog types without `ExcludeIfSeenRule` (e.g. functional).

    An insert that is missing or not eligible is skipped (with a warning)
    and counts as done for the schedule.
    """

    ALIGN_OPTIONS = ("schedule", "spacing")

    def __init__(self, dialog_ids: Union[str, List[str]], interval: float, first_after: Optional[float] = None,
                 max_inserts: Optional[int] = None, align: str = "schedule",
                 eligibility_policy: Optional[EligibilityPolicy] = None):
        self.dialog_ids = [dialog_ids] if isinstance(dialog_ids, str) else list(dialog_ids or [])
        self.interval = interval
        self.first_after = interval if first_after is None else first_after
        self.max_inserts = max_inserts
        self.align = align
        self.eligibility_policy = eligibility_policy

        errs = self.validate()
        if errs:
            raise ValueError("Invalid periodic insert: " + "; ".join(errs))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PeriodicInsert":
        return cls(
            dialog_ids=data.get("dialog_ids") or data.get("dialog_id"),
            interval=data.get("interval"),
            first_after=data.get("first_after"),
            max_inserts=data.get("max_inserts"),
            align=data.get("align", "schedule"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dialog_ids": list(self.dialog_ids),
            "interval": self.interval,
            "first_after": self.first_after,
            "max_inserts": self.max_inserts,
            "align": self.align,
        }

    def validate(self) -> List[str]:
        errs: List[str] = []
        if not self.dialog_ids:
            errs.append("dialog_ids must name at least one dialog")
        if self.interval is None or self.interval <= 0:
            errs.append("interval must be > 0")
        if self.first_after is not None and self.first_after < 0:
            errs.append("first_after must be >= 0")
        if self.max_inserts is not None and self.max_inserts < 0:
            errs.append("max_inserts must be >= 0")
        if self.align not in self.ALIGN_OPTIONS:
            errs.append(f"align must be one of {self.ALIGN_OPTIONS}, got {self.align!r}")
        return errs


class PeriodicTimer:
    """The run-time state of one `PeriodicInsert` during one `resolve_agenda()` pass."""

    def __init__(self, config: PeriodicInsert, start: float):
        self.config = config
        self.next_due = start + config.first_after
        self.inserts = 0
        self._insert_running = False

    def next_insert(self, context, now: float) -> Optional["MiniDialog"]:
        """The dialog to insert now, or None when no (usable) insert is due."""
        if self._insert_running:
            # The previous dialog was an insert and has finished by now.
            self._insert_running = False
            if self.config.align == "spacing":
                self.next_due = now + self.config.interval

        if self.config.max_inserts is not None and self.inserts >= self.config.max_inserts:
            return None
        if now < self.next_due:
            return None

        dialog_id = self.config.dialog_ids[self.inserts % len(self.config.dialog_ids)]
        self.inserts += 1
        self._advance(now)

        dialog = context.registry.get_by_id(dialog_id) if context.registry else None
        if dialog is None:
            logger.warning("PeriodicInsert: no dialog found for id %r, skipping this insert", dialog_id)
            return None
        if not is_dialog_eligible(dialog, context, self.config.eligibility_policy):
            logger.warning("PeriodicInsert: dialog %r is not eligible, skipping this insert", dialog_id)
            return None
        self._insert_running = True
        return dialog

    def _advance(self, now: float) -> None:
        if self.config.align == "spacing":
            # Set again once the insert has finished; until then nothing else is due.
            self.next_due = now + self.config.interval
            return
        self.next_due += self.config.interval
        while self.next_due <= now:
            self.next_due += self.config.interval
