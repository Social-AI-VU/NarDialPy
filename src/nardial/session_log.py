"""Helpers for the per-participant session log (``participants/<id>.json``).

Every event in a session gets a ``timestamp`` in local time, formatted as
``2026-05-06 15:47:04``. The log is saved after every event, so it is complete
up to the moment an interaction is stopped.
"""
import logging
from datetime import datetime
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


def now_timestamp() -> str:
    """Current local time as ``YYYY-MM-DD HH:MM:SS``."""
    return datetime.now().strftime(TIMESTAMP_FORMAT)


def nlu_attempt(result: Any) -> Dict[str, Any]:
    """One listen attempt for an answer's ``attempts`` list: when it ended, what was heard, which intent,
    and whether listening was stopped early by pause or skip_listen."""
    return {
        "timestamp": now_timestamp(),
        "text": getattr(result, "transcript", None) or None,
        "intent": getattr(result, "intent", None),
        "interrupted": getattr(result, "interrupted", False) is True,
    }


class SessionHistory(list):
    """The session's event list. Each appended event gets a timestamp and is passed to ``on_append``.

    ``SessionManager`` uses ``on_append`` to add the event to the session and save the
    participant log straight away. It is a plain ``list`` otherwise, so dialogs use it as before.
    """

    def __init__(self, on_append: Optional[Callable[[Dict[str, Any]], None]] = None):
        super().__init__()
        self._on_append = on_append

    def append(self, entry) -> None:
        if isinstance(entry, dict):
            entry = {"timestamp": entry.get("timestamp") or now_timestamp(),
                     **{k: v for k, v in entry.items() if k != "timestamp"}}
        super().append(entry)
        if self._on_append is not None:
            try:
                self._on_append(entry)
            except Exception as e:
                # Never let a logging problem stop the interaction.
                logger.warning(f"Could not save session event: {e}")

    def extend(self, entries) -> None:
        for entry in entries:
            self.append(entry)
