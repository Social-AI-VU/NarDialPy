"""Times of the robot's speech and of listening, for the session log.

The orchestrator passes one event per listen and per time the robot speaks to its ``on_turn_event``.
The events have no ``text``, because nothing was said in them: what was said is in the events of the moves.
"""
import time
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Dict, List, Optional

LISTEN_EVENT = "listen"
SPEECH_EVENT = "robot_speech"
TURN_EVENT_TYPES = {LISTEN_EVENT, SPEECH_EVENT}

# Why a listen ended.
END_SILENCE = "silence"
END_KEYWORD = "keyword_shortcut"
END_NLU = "nlu_provider"
END_TIMEOUT = "timeout"
END_SKIP = "skip"
END_PAUSE = "pause"
END_CANCELLED = "cancelled"
END_ERROR = "error"


def precise_timestamp() -> str:
    """Current local time as ``YYYY-MM-DD HH:MM:SS.mmm``."""
    return datetime.now().isoformat(sep=" ", timespec="milliseconds")


class ListenTiming:
    """Collects the times of one listen. ``vad()`` and ``transcript()`` can be called from any thread."""

    def __init__(self, listen_type: Optional[str] = None):
        self.listen_type = listen_type
        self._start = time.monotonic()
        self._started_at = precise_timestamp()
        self._vad: List[Dict[str, Any]] = []
        self._transcript = ""
        self._first_transcript_at = None
        self._last_transcript_at = None
        self._stopped_at = None
        self._reason = None

    def start(self) -> None:
        """The NLU provider starts listening now."""
        self._start = time.monotonic()
        self._started_at = precise_timestamp()

    def vad(self, is_speaking: bool) -> None:
        if not self._vad or self._vad[-1]["speaking"] != is_speaking:
            self._vad.append({"at": precise_timestamp(), "speaking": is_speaking})

    def transcript(self, text: str) -> None:
        text = (text or "").strip()
        if not text or text == self._transcript:
            return  # Dialogflow repeats unchanged transcripts
        self._transcript = text
        self._last_transcript_at = precise_timestamp()
        if self._first_transcript_at is None:
            self._first_transcript_at = self._last_transcript_at

    def stop(self, reason: str) -> None:
        """Listening is stopped because of ``reason``. Only the first reason counts."""
        if self._reason is None:
            self._reason = reason
            self._stopped_at = precise_timestamp()

    def event(self, result, timeout: Optional[float]) -> Dict[str, Any]:
        """The event for the session log, for a listen that ends now with ``result`` (None if it failed)."""
        reason = self._reason
        if reason is None:
            timed_out = getattr(result, "timed_out", None)
            if timed_out is None:  # the NLU provider does not tell
                # The margin is for clocks with a low resolution: a wait can seem to end slightly early.
                timed_out = (timeout is not None and time.monotonic() - self._start >= timeout - 0.1
                             and not getattr(result, "transcript", None))
            reason = END_TIMEOUT if timed_out else END_NLU
        return {
            "role": "system",
            "type": LISTEN_EVENT,
            "listen_type": self.listen_type,
            "started_at": self._started_at,
            "vad": list(self._vad),
            "first_transcript_at": self._first_transcript_at,
            "last_transcript_at": self._last_transcript_at,
            "stopped_at": self._stopped_at,
            "ended_at": precise_timestamp(),
            "end_reason": reason,
        }


class SpeechTiming:
    """Collects the times of one time the robot speaks or plays an audio file.

    Used as a context manager around the call that plays the audio, also when that runs in
    ``asyncio.to_thread()``. The device adapter calls ``audio_started()`` in it.
    """

    def __init__(self):
        self._requested_at = precise_timestamp()
        self._audio_started_at = None

    def __enter__(self):
        self._token = _current_speech.set(self)
        return self

    def __exit__(self, *exc):
        _current_speech.reset(self._token)

    def event(self, interrupted: bool) -> Dict[str, Any]:
        """The event for the session log, for speech that ends now."""
        return {
            "role": "system",
            "type": SPEECH_EVENT,
            "requested_at": self._requested_at,
            "audio_started_at": self._audio_started_at,
            "ended_at": precise_timestamp(),
            "interrupted": interrupted,
        }


_current_speech: ContextVar[Optional[SpeechTiming]] = ContextVar("nardial_current_speech", default=None)


def audio_started() -> None:
    """Called by device adapters just before they play audio. Only the first call per time the robot speaks counts."""
    speech = _current_speech.get()
    if speech is not None and speech._audio_started_at is None:
        speech._audio_started_at = precise_timestamp()
