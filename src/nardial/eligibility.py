from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Type, Union

if TYPE_CHECKING:
    from nardial.agenda.items import AgendaContext
    from nardial.dialog_registry import DialogRegistry
    from nardial.mini_dialogs import MiniDialog


class EligibilityScope(Enum):
    SESSION = "session"
    PARTICIPANT = "participant"


@dataclass
class EligibilityContext:
    """Minimal context eligibility rules need to evaluate a dialog.

    Stands in for the richer `AgendaContext` added in a later step, which
    exposes the same attribute names so rules never need to change when
    callers swap one context type for the other.
    """
    registry: Optional["DialogRegistry"] = None
    completed_ids: Iterable[str] = field(default_factory=list)
    session_completed_ids: Iterable[str] = field(default_factory=list)
    user_model: Dict[str, Any] = field(default_factory=dict)
    # 1-indexed number of the current session, when known.
    session_index: Optional[int] = None


class EligibilityRule(ABC):
    # Name used in JSON rule specs; set by `@register_rule`.
    RULE_NAME: Optional[str] = None

    @abstractmethod
    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        ...

    def explain(self, dialog: "MiniDialog", context: EligibilityContext) -> str:
        """Why this rule does not let `dialog` run. Shown to the user when a dialog is skipped."""
        return f"the rule {self.RULE_NAME or type(self).__name__} is not met"

    @classmethod
    def from_dict(cls, params: Dict[str, Any]) -> "EligibilityRule":
        """Build a rule from the params of a JSON rule spec (everything but `"rule"`).

        The default passes params straight to the constructor; override it when
        a param needs converting (e.g. a string to an enum).
        """
        return cls(**params)

    def to_dict(self) -> Dict[str, Any]:
        """Inverse of `from_dict`, including the `"rule"` name. Override to add params."""
        return {"rule": self.RULE_NAME}


_RULES: Dict[str, Type[EligibilityRule]] = {}


def register_rule(name: str) -> Callable[[Type[EligibilityRule]], Type[EligibilityRule]]:
    """Class decorator registering an `EligibilityRule` under `name` for JSON rule specs.

    Sets `cls.RULE_NAME = name`. Re-registering the same class is a no-op;
    registering a different class under a taken name raises `ValueError`.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("rule name must be a non-empty string")

    def decorator(cls: Type[EligibilityRule]) -> Type[EligibilityRule]:
        existing = _RULES.get(name)
        if existing is not None and existing is not cls:
            raise ValueError(f"eligibility rule {name!r} is already registered to {existing.__name__}")
        cls.RULE_NAME = name
        _RULES[name] = cls
        return cls

    return decorator


def get_rule(name: str) -> Optional[Type[EligibilityRule]]:
    return _RULES.get(name)


def rule_names() -> List[str]:
    return list(_RULES)


def build_rule(spec: Union[str, Dict[str, Any]]) -> EligibilityRule:
    """Build a rule from a JSON spec: a rule name, or `{"rule": name, **params}`.

    Raises `ValueError` for an unknown rule or params the rule doesn't accept.
    """
    if isinstance(spec, str):
        name, params = spec, {}
    elif isinstance(spec, dict) and isinstance(spec.get("rule"), str):
        name = spec["rule"]
        params = {k: v for k, v in spec.items() if k != "rule"}
    else:
        raise ValueError(f"rule spec must be a rule name or an object with a 'rule' name, got {spec!r}")

    rule_cls = _RULES.get(name)
    if rule_cls is None:
        raise ValueError(f"unknown eligibility rule {name!r}; known rules: {', '.join(rule_names())}")
    try:
        return rule_cls.from_dict(params)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid params for eligibility rule {name!r}: {exc}") from exc


@register_rule("exclude_if_seen")
class ExcludeIfSeenRule(EligibilityRule):
    """Ineligible once the dialog's id has already been completed.

    `scope=PARTICIPANT` (default) checks the cross-session completed set;
    `scope=SESSION` checks only dialogs completed earlier in this session.
    """

    def __init__(self, scope: EligibilityScope = EligibilityScope.PARTICIPANT):
        self.scope = scope

    @classmethod
    def from_dict(cls, params: Dict[str, Any]) -> "ExcludeIfSeenRule":
        params = dict(params)
        if "scope" in params:
            params["scope"] = EligibilityScope(params["scope"])
        return cls(**params)

    def to_dict(self) -> Dict[str, Any]:
        return {**super().to_dict(), "scope": self.scope.value}

    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        seen_ids = context.session_completed_ids if self.scope == EligibilityScope.SESSION else context.completed_ids
        return dialog.dialog_id not in set(seen_ids)

    def explain(self, dialog: "MiniDialog", context: EligibilityContext) -> str:
        in_this_session = dialog.dialog_id in set(context.session_completed_ids)
        return "already done in this session" if in_this_session else "already done in an earlier session"


@register_rule("dependency_met")
class DependencyMetRule(EligibilityRule):
    """Ineligible unless every id in `dialog.dependencies` has been completed."""

    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        deps = getattr(dialog, "dependencies", []) or []
        completed = set(context.completed_ids)
        return all(dep in completed for dep in deps)

    def explain(self, dialog: "MiniDialog", context: EligibilityContext) -> str:
        completed = set(context.completed_ids)
        missing = [dep for dep in getattr(dialog, "dependencies", []) or [] if dep not in completed]
        return f"needs these minidialogs first: {', '.join(map(str, missing))}"


# Keys of a variable dependency that compare the variable's value.
VALUE_CONDITIONS = ("is", "is_not")


def condition_values(var_dep: Dict[str, Any]) -> List[Any]:
    """The values of a variable dependency's `is` or `is_not` (one value or a list); empty without either."""
    for key in VALUE_CONDITIONS:
        if key in var_dep:
            values = var_dep[key]
            return list(values) if isinstance(values, (list, tuple, set)) else [values]
    return []


def normalize_value(value: Any) -> str:
    """Text used to compare values: capitals and outer spaces do not matter, and neither does
    the type, because a datastore can return a number as text."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip().casefold()


def has_conditions(dialog: "MiniDialog") -> bool:
    """Whether `dialog` needs a variable or a value of one."""
    return any(var_dep.get("required", True) or condition_values(var_dep)
               for var_dep in getattr(dialog, "variable_dependencies", None) or [])


def chapter_versions(dialog: Optional["MiniDialog"], registry: "DialogRegistry") -> List["MiniDialog"]:
    """All dialogs at the same thread and position as `dialog`, itself included; empty outside a thread."""
    thread = getattr(dialog, "thread", None)
    position = getattr(dialog, "position", None)
    if thread is None or position is None:
        return []
    return [d for d in registry.get_by_attr("thread", thread) if getattr(d, "position", None) == position]


def depends_on_version(dialog: "MiniDialog", registry: "DialogRegistry") -> bool:
    """Whether `dialog` depends on one version of a chapter that has several.

    Any other dependency only sets the order, and says nothing about which version fits.
    """
    return any(len(chapter_versions(registry.get_by_id(dep), registry)) > 1
               for dep in getattr(dialog, "dependencies", None) or [])


def version_priority(dialog: "MiniDialog", registry: "DialogRegistry") -> int:
    """How specific a version of a chapter is; the highest that may run goes first, and 0 is a default version."""
    return int(has_conditions(dialog)) + int(depends_on_version(dialog, registry))


def variable_dependency_met(var_dep: Dict[str, Any], user_model: Dict[str, Any]) -> bool:
    """Whether the user model meets one variable dependency."""
    value = user_model.get(var_dep["variable"])
    required = var_dep.get("required", True)
    values = condition_values(var_dep)
    if not values:
        return bool(value) or not required
    # False and 0 are values that a condition can ask for, so only these two count as "not set".
    if value is None or value == "":
        return not required
    matches = normalize_value(value) in {normalize_value(v) for v in values}
    return matches if "is" in var_dep else not matches


def describe_variable_dependency(var_dep: Dict[str, Any]) -> str:
    """Readable form of a variable dependency, e.g. ``path is 'cave' or 'sea'``."""
    values = " or ".join(repr(v) for v in condition_values(var_dep))
    if not values:
        return f"{var_dep['variable']} is set"
    return f"{var_dep['variable']} {'is' if 'is' in var_dep else 'is not'} {values}"


@register_rule("variable_dependency_met")
class VariableDependencyMetRule(EligibilityRule):
    """Ineligible unless every variable dependency is met by the user model.

    A required variable must be set. With `is` or `is_not` its value must also
    (not) be one of the given values; if the variable is not required, that
    only counts once it is set.
    """

    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        return all(variable_dependency_met(var_dep, context.user_model)
                   for var_dep in getattr(dialog, "variable_dependencies", None) or [])

    def explain(self, dialog: "MiniDialog", context: EligibilityContext) -> str:
        needs = [describe_variable_dependency(var_dep) for var_dep in getattr(dialog, "variable_dependencies", None) or []
                 if not variable_dependency_met(var_dep, context.user_model)]
        return f"only runs when {' and '.join(needs)}"


@register_rule("narrative_ordering")
class NarrativeOrderingRule(EligibilityRule):
    """Ineligible if an earlier position in the same thread is not done yet, or its own position already is.

    Dialogs at the same position are versions of one chapter: the position is
    done as soon as one of them has been completed. Whether this dialog itself
    was completed is left to `ExcludeIfSeenRule`.

    Duck-types via `getattr(dialog, "thread"/"position", None)` and looks up
    siblings through `context.registry.get_by_attr(...)` rather than
    `isinstance(dialog, NarrativeDialog)` — this is what lets `eligibility.py`
    avoid importing `mini_dialogs.py` at runtime (see module docstring).
    """

    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        thread = getattr(dialog, "thread", None)
        position = getattr(dialog, "position", None)
        if thread is None or position is None or context.registry is None:
            return True

        completed = set(context.completed_ids)
        earlier, done = set(), set()
        for sibling in context.registry.get_by_attr("thread", thread):
            sibling_position = getattr(sibling, "position", None)
            if sibling_position is None or sibling.dialog_id == dialog.dialog_id:
                continue
            if sibling_position < position:
                earlier.add(sibling_position)
            if sibling.dialog_id in completed:
                done.add(sibling_position)
        return position not in done and earlier <= done

    def explain(self, dialog: "MiniDialog", context: EligibilityContext) -> str:
        completed = set(context.completed_ids)
        if any(d.dialog_id in completed for d in chapter_versions(dialog, context.registry)
               if d.dialog_id != dialog.dialog_id):
            return f"another version of this chapter of the story {dialog.thread!r} is already done"
        return f"an earlier chapter of the story {dialog.thread!r} is not done yet"


class EligibilityPolicy:
    def __init__(self, rules: Optional[List[EligibilityRule]] = None):
        self.rules = list(rules or [])

    def is_eligible(self, dialog: "MiniDialog", context: EligibilityContext) -> bool:
        return all(rule.is_eligible(dialog, context) for rule in self.rules)


def is_dialog_eligible(dialog: "MiniDialog", context: "AgendaContext",
                        policy: Optional[EligibilityPolicy] = None) -> bool:
    """Determine whether `dialog` can run right now.

    Delegates to `policy` if given, otherwise the dialog class's own
    `DEFAULT_ELIGIBILITY` rules (see `mini_dialogs.py`). Operates directly on
    an `AgendaContext` (or any object exposing the same `registry`/
    `completed_ids`/`session_completed_ids`/`user_model` attributes -- this
    module never imports `AgendaContext` at runtime, only for type hints, to
    avoid a cycle with `agenda/items.py`). Replaces the legacy flat
    `(dialog, completed_ids, user_model, all_dialogs)` signature previously
    exposed via a now-removed static helper class.
    """
    effective_policy = policy or EligibilityPolicy(list(getattr(type(dialog), "DEFAULT_ELIGIBILITY", [])))
    return effective_policy.is_eligible(dialog, context)


def ineligibility_reasons(dialog: "MiniDialog", context: "AgendaContext",
                          policy: Optional[EligibilityPolicy] = None) -> List[str]:
    """Why `dialog` cannot run right now, one reason per rule that is not met. Empty when it can."""
    rules = policy.rules if policy else list(getattr(type(dialog), "DEFAULT_ELIGIBILITY", []))
    return [rule.explain(dialog, context) for rule in rules if not rule.is_eligible(dialog, context)]
