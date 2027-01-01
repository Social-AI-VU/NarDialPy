"""Checks on loaded dialogs that find likely authoring mistakes, such as a story that can get stuck.

Everything reported here is valid JSON that loads and runs, so these are warnings and not errors.
"""
from collections import defaultdict
from typing import Any, Dict, Iterator, List, Optional, Set

from nardial.dialog_registry import DialogRegistry
from nardial.eligibility import (
    VariableDependencyMetRule, condition_values, describe_variable_dependency, has_conditions, normalize_value,
)
from nardial.mini_dialogs import MiniDialog
from nardial.moves import MOVE_ASK_OPTIONS, MOVE_ASK_YESNO, MOVE_WAIT_FOR_WEB_INPUT


def check_story(registry: DialogRegistry) -> List[str]:
    """Return a warning for each likely mistake in the conditions and chapters of the dialogs."""
    dialogs = list(registry.by_id.values())
    chapters: Dict[Any, List[MiniDialog]] = defaultdict(list)
    for dialog in dialogs:
        if getattr(dialog, "thread", None) is not None and getattr(dialog, "position", None) is not None:
            chapters[dialog.thread, dialog.position].append(dialog)
    return [*_check_conditions(dialogs), *_check_chapters(chapters, registry)]


def _check_conditions(dialogs: List[MiniDialog]) -> Iterator[str]:
    """Value conditions that are ignored, or that no dialog can meet."""
    settable = _settable_values(dialogs)
    for dialog in dialogs:
        conditions = [d for d in dialog.variable_dependencies if condition_values(d)]
        if conditions and not any(isinstance(rule, VariableDependencyMetRule)
                                  for rule in getattr(dialog, "DEFAULT_ELIGIBILITY", [])):
            yield (f"{dialog.dialog_id!r} has a condition ({describe_variable_dependency(conditions[0])}), "
                   f"but dialogs of type {dialog.TYPE_NAME!r} ignore variable_dependencies")
            continue
        for var_dep in conditions:
            variable = var_dep["variable"]
            if variable not in settable:
                yield (f"{dialog.dialog_id!r} depends on the value of {variable!r}, but no dialog sets that variable. "
                       f"Check the spelling, unless your own Python code sets it")
                continue
            possible = settable[variable]
            if possible is None:
                continue
            for value in condition_values(var_dep):
                if normalize_value(value) not in possible:
                    yield (f"{dialog.dialog_id!r} compares {variable!r} with {value!r}, but the dialogs only set it to "
                           f"{', '.join(repr(v) for v in sorted(possible))}")


def _check_chapters(chapters: Dict[Any, List[MiniDialog]], registry: DialogRegistry) -> Iterator[str]:
    """Chapters (positions in a thread) where the story can get stuck."""
    for (thread, position), versions in sorted(chapters.items(), key=lambda item: (str(item[0][0]), item[0][1])):
        place = f"thread {thread!r}, position {position}"

        if all(has_conditions(d) for d in versions) and any(
                condition_values(var_dep) for d in versions for var_dep in d.variable_dependencies):
            yield (f"{place} has no default version (one without variable_dependencies). The story stops there when "
                   f"none of the conditions fit, for example because a question was not answered")

        for dialog in versions:
            for dependency in dialog.dependencies:
                if registry.get_by_id(dependency) is None:
                    yield f"{dialog.dialog_id!r} ({place}) depends on {dependency!r}, but there is no such dialog"

        # Only one version of a chapter runs, so a later chapter cannot count on one particular version.
        # Versions with conditions may not fit, so the ones without have to cover every path.
        certain = [d for d in versions if not has_conditions(d)] or versions
        for other, other_versions in chapters.items():
            ids = {d.dialog_id for d in other_versions}
            needed = [ids & set(d.dependencies) for d in certain]
            if len(ids) < 2 or not all(needed):
                continue
            missing = ids - set().union(*needed)
            if missing:
                yield (f"{place} may not continue after {_names(missing)}: it only has a version without conditions "
                       f"for {_names(ids - missing)}, another version of the same chapter")


def _names(ids: Set[str]) -> str:
    return ", ".join(repr(i) for i in sorted(ids))


def _settable_values(dialogs: List[MiniDialog]) -> Dict[str, Optional[Set[str]]]:
    """The values that the dialogs can give each variable (normalized), or None when it can be anything."""
    settable: Dict[str, Optional[Set[str]]] = {}

    def add(variable: str, values: Optional[List[Any]]) -> None:
        known = settable.setdefault(variable, set())
        # An option with a %variable% is only known when the dialog runs.
        if values is None or known is None or any("%" in str(v) for v in values):
            settable[variable] = None
        else:
            known.update(normalize_value(v) for v in values)

    for dialog in dialogs:
        for prerequisite in dialog.prerequisites or []:
            values = prerequisite.get("set_variable") if isinstance(prerequisite, dict) else None
            for variable, value in (values.items() if isinstance(values, dict) else ()):
                add(variable, [value])
        for move in _iter_moves(dialog.moves):
            variable = move.get("set_variable")
            if not isinstance(variable, str):
                continue
            if move.get("type") == MOVE_ASK_YESNO:
                add(variable, ["yes", "no", "dontknow"])
            elif move.get("type") in (MOVE_ASK_OPTIONS, MOVE_WAIT_FOR_WEB_INPUT):
                add(variable, move.get("options") or [])
            else:
                add(variable, None)
    return settable


def _iter_moves(node: Any) -> Iterator[Dict[str, Any]]:
    """Every move in `node`, including those nested in branches."""
    if isinstance(node, dict):
        if "type" in node:
            yield node
        for value in node.values():
            yield from _iter_moves(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_moves(value)
