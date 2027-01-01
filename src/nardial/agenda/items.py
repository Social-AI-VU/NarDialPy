import copy
import logging
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from nardial.agenda.periodic import PeriodicInsert
from nardial.agenda.slot_bounds import SlotBounds
from nardial.eligibility import (
    EligibilityPolicy, describe_variable_dependency, is_dialog_eligible, variable_dependency_met, version_priority,
)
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

    def mark_completed(self, dialog_id: str) -> None:
        if dialog_id not in self.completed_ids:
            self.completed_ids.append(dialog_id)
        if dialog_id not in self.session_completed_ids:
            self.session_completed_ids.append(dialog_id)


class AgendaItem(ABC):
    """A single entry on a session agenda.

    Resolves against an `AgendaContext` to a concrete dialog to run next,
    or `None` if nothing currently qualifies.

    An item that has `bounds` may also have a `periodic` attribute (a
    `PeriodicInsert`): `resolve_agenda()` then inserts a dialog between the
    item's dialogs every so many seconds or dialogs. The built-in slots take it as a
    constructor argument; a custom slot only needs to set `self.periodic`.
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

    Dialogs at the same position are versions of one chapter. A version
    that fits because of its `variable_dependencies`, or because it depends on
    one version of an earlier chapter, goes before a default version, and one
    with both goes first (see `version_priority`). Remaining ties are broken
    randomly. When no version fits, the story waits at that position and a
    warning says why.
    """

    def __init__(self, thread: str, bounds: Optional[SlotBounds] = None,
                 eligibility_policy: Optional[EligibilityPolicy] = None,
                 periodic: Optional[PeriodicInsert] = None):
        self.thread = thread
        self.bounds = bounds or SlotBounds()
        self.eligibility_policy = eligibility_policy
        self.periodic = periodic

    def resolve(self, context: AgendaContext) -> Optional["MiniDialog"]:
        if context.registry is None:
            logger.warning("NarrativeSlot(thread=%r): no registry on context", self.thread)
            return None

        candidates = context.registry.get_by_attr("thread", self.thread)
        eligible = [d for d in candidates if is_dialog_eligible(d, context, self.eligibility_policy)]
        positioned = [d for d in eligible if getattr(d, "position", None) is not None]
        if not positioned:
            self._log_no_candidates(candidates, context)
            return None

        min_position = min(d.position for d in positioned)
        lowest = [d for d in positioned if d.position == min_position]
        priorities = [version_priority(d, context.registry) for d in lowest]
        return random.choice([d for d, priority in zip(lowest, priorities) if priority == max(priorities)])

    def _log_no_candidates(self, candidates: List["MiniDialog"], context: AgendaContext) -> None:
        """Log whether the story is finished or stuck, and if stuck, what each version still needs."""
        completed = set(context.completed_ids)
        positions = {d.position for d in candidates if getattr(d, "position", None) is not None}
        waiting = positions - {getattr(d, "position", None) for d in candidates if d.dialog_id in completed}
        if not waiting:
            if positions:
                logger.info("NarrativeSlot(thread=%r): the story is finished", self.thread)
            else:
                logger.warning("NarrativeSlot(thread=%r): no eligible candidates", self.thread)
            return

        position = min(waiting)
        reasons = []
        for dialog in candidates:
            if getattr(dialog, "position", None) != position:
                continue
            needs = [f"dialog {dep!r} completed" for dep in dialog.dependencies if dep not in completed]
            needs += [f"{describe_variable_dependency(var_dep)} (now {context.user_model.get(var_dep['variable'])!r})"
                      for var_dep in dialog.variable_dependencies
                      if not variable_dependency_met(var_dep, context.user_model)]
            reasons.append(f"{dialog.dialog_id!r} needs {' and '.join(needs) or 'another eligibility rule to allow it'}")
        logger.warning("NarrativeSlot(thread=%r): the story cannot continue, no dialog at position %s can run: %s",
                       self.thread, position, "; ".join(reasons))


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
                 include_types: Optional[List[str]] = None, exclude_types: Optional[List[str]] = None,
                 periodic: Optional[PeriodicInsert] = None):
        self.bounds = bounds or SlotBounds()
        self.topics_filter = list(topics_filter) if topics_filter else None
        self.eligibility_policy = eligibility_policy
        self.include_types = _as_name_list(include_types)
        self.exclude_types = _as_name_list(exclude_types)
        self.periodic = periodic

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
                 eligibility_policy: Optional[EligibilityPolicy] = None,
                 periodic: Optional[PeriodicInsert] = None):
        self.functional_type = functional_type
        self.bounds = bounds or SlotBounds()
        self.eligibility_policy = eligibility_policy
        self.periodic = periodic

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


def coerce_agenda_item(item: Union[str, Dict[str, Any], AgendaItem]) -> AgendaItem:
    """Coerce a raw agenda entry (string id, dict, or AgendaItem) into an AgendaItem.

    Uses manual type-string dispatch rather than a Pydantic discriminated
    union. Recognized dict `"type"` values:
    `"dialog_ref"`, `"narrative_slot"`, `"chitchat_slot"`, `"functional_slot"`,
    `"llm_dialog_ref"`. The slot types (`narrative_slot`, `chitchat_slot`,
    `functional_slot`) also accept a `"periodic"` object (see `PeriodicInsert`).
    """
    if isinstance(item, AgendaItem):
        return item
    if isinstance(item, str):
        return DialogRef(id=item)
    if isinstance(item, dict):
        item_type = item.get("type")
        periodic = PeriodicInsert.from_dict(item["periodic"]) if item.get("periodic") else None
        if periodic is not None and item_type not in ("narrative_slot", "chitchat_slot", "functional_slot"):
            raise ValueError(f"'periodic' only works on a slot that repeats, not on {item_type!r}")
        if item_type == "dialog_ref":
            return DialogRef(id=item["id"])
        if item_type == "narrative_slot":
            return NarrativeSlot(thread=item["thread"], bounds=SlotBounds.from_dict(item.get("bounds")),
                                 periodic=periodic)
        if item_type == "chitchat_slot":
            return ChitchatSlot(
                bounds=SlotBounds.from_dict(item.get("bounds")),
                topics_filter=item.get("topics_filter"),
                include_types=item.get("include_types"),
                exclude_types=item.get("exclude_types"),
                periodic=periodic,
            )
        if item_type == "functional_slot":
            return FunctionalSlot(
                functional_type=item["functional_type"],
                bounds=SlotBounds.from_dict(item.get("bounds")),
                periodic=periodic,
            )
        if item_type == "llm_dialog_ref":
            return LLMDialogRef(
                id=item["id"],
                max_turns=item.get("max_turns"),
                duration=item.get("duration"),
            )
        raise ValueError(f"Unknown agenda item type: {item_type!r}")
    raise ValueError(f"Unsupported agenda item: {item!r}")
