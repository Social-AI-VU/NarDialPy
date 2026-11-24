import copy
import logging
import random
from abc import ABC, abstractmethod
from time import monotonic
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from nardial.agenda.slot_bounds import SlotBounds
from nardial.eligibility import EligibilityPolicy, is_dialog_eligible
from nardial.mini_dialogs import DialogType, LLMDialog

if TYPE_CHECKING:
    from nardial.dialog_registry import DialogRegistry
    from nardial.mini_dialogs import MiniDialog

logger = logging.getLogger(__name__)


@dataclass
class AgendaContext:
    """Mutable state agenda items resolve against.

    Exposes the same attribute names as `eligibility.EligibilityContext`
    (`registry`, `completed_ids`, `session_completed_ids`, `user_model`,
    `session_index`) so it can be passed anywhere an `EligibilityContext`
    is expected, plus the fields agenda items themselves need
    (`topics_of_interest`, `mark_completed`).
    """
    registry: Optional["DialogRegistry"] = None
    completed_ids: List[str] = field(default_factory=list)
    session_completed_ids: List[str] = field(default_factory=list)
    user_model: Dict[str, Any] = field(default_factory=dict)
    topics_of_interest: List[str] = field(default_factory=list)
    # 1-indexed number of the current session, when known (see `SessionManager`).
    session_index: Optional[int] = None
    # Per-run state of agenda items that need it (e.g. `PeriodicSlot`'s timer),
    # keyed by `id(item)`. Kept here rather than on the items so the same
    # agenda can be reused for a new session: a new context starts clean.
    item_state: Dict[int, Any] = field(default_factory=dict)

    def mark_completed(self, dialog_id: str) -> None:
        if dialog_id not in self.completed_ids:
            self.completed_ids.append(dialog_id)
        if dialog_id not in self.session_completed_ids:
            self.session_completed_ids.append(dialog_id)


class AgendaItem(ABC):
    """A single entry on a session agenda.

    Resolves against an `AgendaContext` to a concrete dialog to run next,
    or `None` if nothing currently qualifies.
    """

    @abstractmethod
    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        ...


class DialogRef(AgendaItem):
    """Pins a specific dialog by id. No `bounds` attribute: always resolves at most once."""

    def __init__(self, id: str):
        self.id = id

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        dialog = context.registry.get_by_id(self.id) if context.registry else None
        if dialog is None:
            logger.warning("DialogRef: no dialog found for id %r", self.id)
        return dialog


class NarrativeSlot(AgendaItem):
    """Resolves to the lowest-position eligible dialog in `thread`.

    Ties (multiple eligible dialogs at the same lowest position) are broken
    randomly.
    """

    def __init__(self, thread: str, bounds: Optional[SlotBounds] = None,
                 eligibility_policy: Optional[EligibilityPolicy] = None):
        self.thread = thread
        self.bounds = bounds or SlotBounds()
        self.eligibility_policy = eligibility_policy

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        if context.registry is None:
            logger.warning("NarrativeSlot(thread=%r): no registry on context", self.thread)
            return None

        candidates = context.registry.get_by_attr("thread", self.thread)
        eligible = [d for d in candidates if is_dialog_eligible(d, context, self.eligibility_policy)]
        positioned = [d for d in eligible if getattr(d, "position", None) is not None]
        if not positioned:
            logger.warning("NarrativeSlot(thread=%r): no eligible candidates", self.thread)
            return None

        min_position = min(d.position for d in positioned)
        lowest = [d for d in positioned if d.position == min_position]
        return random.choice(lowest)


def _as_name_list(names: Union[str, List[str], None]) -> Optional[List[str]]:
    """Normalize a single name or a list of names; a bare string must not be split into characters."""
    if not names:
        return None
    if isinstance(names, str):
        return [names]
    return list(names)


class ChitchatSlot(AgendaItem):
    """Resolves to the eligible `ChitchatDialog` with the most topic overlap with `context.topics_of_interest`.

    Ties are broken randomly (shuffle before the stable sort by overlap
    count). `topics_filter`, when given, restricts candidates to dialogs
    that share at least one topic with it before ranking.

    `include_types` / `exclude_types` filter candidates by their JSON dialog
    type name (`TYPE_NAME`, e.g. `"chitchat"` or a custom subtype such as
    `"evening_chitchat"`). Names match exactly, so `"chitchat"` means only
    plain chitchat dialogs, not its subtypes. When both are given, a type in
    both lists is excluded.
    """

    def __init__(self, bounds: Optional[SlotBounds] = None, topics_filter: Optional[List[str]] = None,
                 eligibility_policy: Optional[EligibilityPolicy] = None,
                 include_types: Optional[List[str]] = None, exclude_types: Optional[List[str]] = None):
        self.bounds = bounds or SlotBounds()
        self.topics_filter = list(topics_filter) if topics_filter else None
        self.eligibility_policy = eligibility_policy
        self.include_types = _as_name_list(include_types)
        self.exclude_types = _as_name_list(exclude_types)

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        if context.registry is None:
            logger.warning("ChitchatSlot: no registry on context")
            return None

        candidates = context.registry.get_by_type(DialogType.CHITCHAT)
        if self.include_types:
            candidates = [d for d in candidates if getattr(d, "TYPE_NAME", None) in self.include_types]
        if self.exclude_types:
            candidates = [d for d in candidates if getattr(d, "TYPE_NAME", None) not in self.exclude_types]
        if self.topics_filter:
            filter_set = {str(t).lower() for t in self.topics_filter}
            candidates = [
                d for d in candidates
                if filter_set & {str(t).lower() for t in getattr(d, "topics", [])}
            ]

        eligible = [d for d in candidates if is_dialog_eligible(d, context, self.eligibility_policy)]
        if not eligible:
            logger.warning("ChitchatSlot: no eligible candidates")
            return None

        random.shuffle(eligible)
        interests = {str(t).lower() for t in (context.topics_of_interest or [])}

        def overlap(dialog: "MiniDialog") -> int:
            topics = {str(t).lower() for t in getattr(dialog, "topics", [])}
            return len(topics & interests)

        eligible.sort(key=overlap, reverse=True)
        return eligible[0]


class FunctionalSlot(AgendaItem):
    """Resolves to a random eligible `FunctionalDialog` of `functional_type`.

    `FunctionalDialog.DEFAULT_ELIGIBILITY` deliberately has no
    `ExcludeIfSeenRule` (see `mini_dialogs.py`), so a functional dialog like
    a greeting or farewell stays eligible even after it has already run.
    """

    def __init__(self, functional_type: str, bounds: Optional[SlotBounds] = None,
                 eligibility_policy: Optional[EligibilityPolicy] = None):
        self.functional_type = functional_type
        self.bounds = bounds or SlotBounds()
        self.eligibility_policy = eligibility_policy

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        if context.registry is None:
            logger.warning("FunctionalSlot(functional_type=%r): no registry on context", self.functional_type)
            return None

        candidates = context.registry.get_by_attr("functional_type", self.functional_type)
        eligible = [d for d in candidates if is_dialog_eligible(d, context, self.eligibility_policy)]
        if not eligible:
            logger.warning("FunctionalSlot(functional_type=%r): no eligible candidates", self.functional_type)
            return None

        return random.choice(eligible)


class LLMDialogRef(AgendaItem):
    """Pins a specific `LLMDialog` by id, with optional per-slot overrides.

    No `bounds` attribute: always resolves at most once. Warns and returns
    `None` if the id is missing or doesn't refer to an `LLMDialog`, never
    raises. When `max_turns`/`duration` overrides are set, the resolved
    dialog is a shallow copy so the registry's original is left untouched.
    """

    def __init__(self, id: str, max_turns: Optional[int] = None, duration: Optional[float] = None):
        self.id = id
        self.max_turns = max_turns
        self.duration = duration

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        dialog = context.registry.get_by_id(self.id) if context.registry else None
        if dialog is None:
            logger.warning("LLMDialogRef: no dialog found for id %r", self.id)
            return None
        if not isinstance(dialog, LLMDialog):
            logger.warning("LLMDialogRef: dialog %r is not an LLMDialog (got %s)", self.id, type(dialog).__name__)
            return None

        if self.max_turns is None and self.duration is None:
            return dialog

        dialog = copy.copy(dialog)
        if self.max_turns is not None:
            dialog.max_turns = self.max_turns
        if self.duration is not None:
            dialog.duration = self.duration
        return dialog


class PeriodicSlot(AgendaItem):
    """Runs `inner` and inserts one of `dialog_ids` every `interval` seconds.

    Inserts only happen between dialogs: when the next dialog is asked for
    and an insert is due, the next id in `dialog_ids` (rotating) is returned
    instead of resolving `inner`. A dialog that is still running is never
    interrupted, so an insert can come later than planned when a dialog runs
    long.

    The slot repeats on `inner`'s `bounds`, and only `inner`'s dialogs count
    towards `count_min`/`count_max`; time spent on inserts does count towards
    `duration_min`/`duration_max`.

    - `first_after`: seconds from the slot's first dialog until the first
      insert (defaults to `interval`).
    - `max_inserts`: stop inserting after this many inserts (no limit by default).
    - `align="schedule"` keeps inserts on a fixed rhythm counted from the
      start (60, 120, 180 s, ...; inserts missed because a dialog ran long
      are skipped, not stacked); `align="spacing"` waits `interval` seconds
      after each insert has finished instead.

    An inserted dialog that is missing or not eligible is skipped (with a
    warning) and counts as done for the schedule. Inserting the same dialog
    more than once only works for dialog types without `ExcludeIfSeenRule`
    (e.g. functional dialogs), unless `eligibility_policy` says otherwise.
    """

    ALIGN_OPTIONS = ("schedule", "spacing")

    def __init__(self, inner: Union[str, Dict[str, Any], AgendaItem], dialog_ids: Union[str, List[str]],
                 interval: float, first_after: Optional[float] = None, max_inserts: Optional[int] = None,
                 align: str = "schedule", eligibility_policy: Optional[EligibilityPolicy] = None):
        self.inner = coerce_agenda_item(inner)
        self.dialog_ids = _as_name_list(dialog_ids)
        self.interval = interval
        self.first_after = interval if first_after is None else first_after
        self.max_inserts = max_inserts
        self.align = align
        self.eligibility_policy = eligibility_policy

        if not self.dialog_ids:
            raise ValueError("PeriodicSlot needs at least one dialog id to insert")
        if interval is None or interval <= 0:
            raise ValueError("PeriodicSlot interval must be > 0")
        if self.first_after < 0:
            raise ValueError("PeriodicSlot first_after must be >= 0")
        if max_inserts is not None and max_inserts < 0:
            raise ValueError("PeriodicSlot max_inserts must be >= 0")
        if align not in self.ALIGN_OPTIONS:
            raise ValueError(f"PeriodicSlot align must be one of {self.ALIGN_OPTIONS}, got {align!r}")

    @property
    def bounds(self) -> Optional[SlotBounds]:
        return getattr(self.inner, "bounds", None)

    def _state(self, context: AgendaContext) -> Dict[str, Any]:
        return context.item_state.setdefault(id(self), {
            "next_due": None, "inserts": 0, "insert_running": False, "last_was_insert": False,
        })

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        state = self._state(context)
        now = monotonic()
        if state["next_due"] is None:
            state["next_due"] = now + self.first_after
        if state["insert_running"]:
            # The previous dialog was an insert and has finished by now.
            state["insert_running"] = False
            if self.align == "spacing":
                state["next_due"] = now + self.interval

        state["last_was_insert"] = False
        if self._insert_due(state, now):
            dialog = self._next_insert(state, context)
            self._advance_schedule(state, now)
            if dialog is not None:
                state["last_was_insert"] = True
                state["insert_running"] = True
                return dialog

        return self.inner.resolve(context)

    def counts_toward_bounds(self, context: AgendaContext) -> bool:
        """False when the dialog just resolved was an insert (see `resolve_agenda`)."""
        return not self._state(context)["last_was_insert"]

    def _insert_due(self, state: Dict[str, Any], now: float) -> bool:
        if self.max_inserts is not None and state["inserts"] >= self.max_inserts:
            return False
        return now >= state["next_due"]

    def _next_insert(self, state: Dict[str, Any], context: AgendaContext) -> Optional["MiniDialog"]:
        dialog_id = self.dialog_ids[state["inserts"] % len(self.dialog_ids)]
        state["inserts"] += 1
        dialog = context.registry.get_by_id(dialog_id) if context.registry else None
        if dialog is None:
            logger.warning("PeriodicSlot: no dialog found for id %r, skipping this insert", dialog_id)
            return None
        if not is_dialog_eligible(dialog, context, self.eligibility_policy):
            logger.warning("PeriodicSlot: dialog %r is not eligible, skipping this insert", dialog_id)
            return None
        return dialog

    def _advance_schedule(self, state: Dict[str, Any], now: float) -> None:
        if self.align == "spacing":
            # Set properly once the insert has finished (next resolve); until
            # then, nothing else is due.
            state["next_due"] = now + self.interval
            return
        state["next_due"] += self.interval
        while state["next_due"] <= now:
            state["next_due"] += self.interval


def coerce_agenda_item(item: Union[str, Dict[str, Any], AgendaItem]) -> AgendaItem:
    """Coerce a raw agenda entry (string id, dict, or AgendaItem) into an AgendaItem.

    Uses manual type-string dispatch rather than a Pydantic discriminated
    union. Recognized dict `"type"` values:
    `"dialog_ref"`, `"narrative_slot"`, `"chitchat_slot"`, `"functional_slot"`,
    `"llm_dialog_ref"`, `"periodic_slot"`.
    """
    if isinstance(item, AgendaItem):
        return item
    if isinstance(item, str):
        return DialogRef(id=item)
    if isinstance(item, dict):
        item_type = item.get("type")
        if item_type == "dialog_ref":
            return DialogRef(id=item["id"])
        if item_type == "narrative_slot":
            return NarrativeSlot(thread=item["thread"], bounds=SlotBounds.from_dict(item.get("bounds")))
        if item_type == "chitchat_slot":
            return ChitchatSlot(
                bounds=SlotBounds.from_dict(item.get("bounds")),
                topics_filter=item.get("topics_filter"),
                include_types=item.get("include_types"),
                exclude_types=item.get("exclude_types"),
            )
        if item_type == "functional_slot":
            return FunctionalSlot(
                functional_type=item["functional_type"],
                bounds=SlotBounds.from_dict(item.get("bounds")),
            )
        if item_type == "llm_dialog_ref":
            return LLMDialogRef(
                id=item["id"],
                max_turns=item.get("max_turns"),
                duration=item.get("duration"),
            )
        if item_type == "periodic_slot":
            return PeriodicSlot(
                inner=item["inner"],
                dialog_ids=item.get("dialog_ids") or item.get("dialog_id"),
                interval=item["interval"],
                first_after=item.get("first_after"),
                max_inserts=item.get("max_inserts"),
                align=item.get("align", "schedule"),
            )
        raise ValueError(f"Unknown agenda item type: {item_type!r}")
    raise ValueError(f"Unsupported agenda item: {item!r}")
