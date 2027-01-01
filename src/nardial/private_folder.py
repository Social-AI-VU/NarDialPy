"""Keeps folders with participant data out of Git, in every project that uses NarDial."""
import logging
from pathlib import Path
from typing import Iterable, Union

logger = logging.getLogger(__name__)

_COMMENT = "# Made by NarDial. These files can hold data of participants, so Git ignores them.\n"


def keep_out_of_git(folder: Union[str, Path], patterns: Iterable[str] = ("*",)) -> None:
    """Put a ``.gitignore`` in ``folder`` that ignores ``patterns``, by default all its contents.

    Give patterns for a folder that the user chooses, because it can also hold other files.

    Does nothing when the folder does not exist or already has a ``.gitignore``. Git keeps following files that were
    committed before. A failure is only a warning, because a session must not stop for this.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return
    try:
        with open(folder / ".gitignore", "x", encoding="utf-8") as f:
            f.write(_COMMENT + "".join(f"{pattern}\n" for pattern in patterns))
    except FileExistsError:
        pass
    except OSError as e:
        logger.warning(f"Could not make {folder / '.gitignore'}. Make sure that this folder does not go to GitHub. ({e})")
