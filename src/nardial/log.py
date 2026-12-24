"""Shows the messages of the ``nardial`` loggers in the terminal.

Modules log with ``logging.getLogger(__name__)``. The level is INFO until ``InteractionConfig(log_level=...)``
is applied. The messages do not go through SIC's logger: that one sends them over Redis, so a warning that
Redis is not available would get lost.
"""
import logging
import sys


class TerminalHandler(logging.StreamHandler):
    """Writes to the terminal, unless the program's own logging setup (e.g. ``logging.basicConfig()``) already does."""

    def emit(self, record):
        for handler in logging.getLogger().handlers:
            if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
                return
        super().emit(record)

    @property
    def stream(self):
        return sys.stdout  # looked up for each message, since it can be replaced while the program runs

    @stream.setter
    def stream(self, value):
        pass


def setup_logging() -> None:
    """Called when ``nardial`` is imported. Keeps a level that the program has already set."""
    logger = logging.getLogger("nardial")
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    if not any(isinstance(handler, TerminalHandler) for handler in logger.handlers):
        handler = TerminalHandler()
        handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(handler)


def set_log_level(level: int) -> None:
    logging.getLogger("nardial").setLevel(level)
