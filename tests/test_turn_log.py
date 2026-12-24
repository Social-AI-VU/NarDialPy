"""Tests for the turn-taking times in the session log, which nobody would miss until the data is analysed."""
import asyncio
import threading
from datetime import datetime
from unittest.mock import Mock

import pytest

from nardial.controls import SessionControl
from nardial.interaction_orchestrator import InteractionConfig, InteractionOrchestrator
from nardial.providers.nlu import NLUResult
from nardial.turn_log import audio_started


class FakeNLU:
    """Reports ``transcripts`` right away, then listens until it is cancelled or ``duration`` has passed."""
    supports_interim_results = True

    def __init__(self, transcripts=(), duration=None):
        self.transcripts = transcripts
        self.duration = duration
        self.cancelled = threading.Event()

    def listen(self, context=None, timeout=10.0, on_interim=None):
        for transcript in self.transcripts:
            on_interim(transcript, False)
        self.cancelled.wait(timeout if self.duration is None else self.duration)
        return NLUResult(transcript=self.transcripts[-1] if self.transcripts else "")

    def cancel(self):
        self.cancelled.set()


class FakeVAD:
    def start(self, on_change):
        on_change(True)
        on_change(False)

    def stop(self):
        pass


def make_orchestrator(nlu=None, **config):
    # Skip __init__, which sets up logging and SIC services.
    orch = object.__new__(InteractionOrchestrator)
    orch.interaction_conf = InteractionConfig(signal_listening_behavior=False, **config)
    orch.nlu_provider = nlu
    orch.vad_provider = FakeVAD()
    orch.logger = Mock()
    orch._log_queue = orch.screen_provider = None
    orch.control = SessionControl(orch.interaction_conf.controls) if orch.interaction_conf.controls else None
    orch.events = []
    orch.on_turn_event = orch.events.append
    return orch


@pytest.mark.parametrize("nlu, config, keywords, timeout, reason", [
    (FakeNLU(["I", "I like dogs"]), {"vad_endpointing": True, "vad_silence_delay": 0.05}, None, 5, "silence"),
    (FakeNLU(["yes"]), {}, {"yesno_yes": ["yes"]}, 5, "keyword_shortcut"),
    (FakeNLU(["I like dogs"], duration=0.05), {}, None, 5, "nlu_provider"),
    (FakeNLU(), {}, None, 0.05, "timeout"),
])
async def test_listen_event(nlu, config, keywords, timeout, reason):
    orch = make_orchestrator(nlu, **config)
    await orch.listen(timeout=timeout, keywords=keywords, listen_type="ask_open")

    [event] = orch.events
    assert (event["type"], event["listen_type"], event["end_reason"]) == ("listen", "ask_open", reason)
    assert [change["speaking"] for change in event["vad"]] == ([True, False] if reason == "silence" else [])
    assert (event["stopped_at"] is not None) == (reason in ("silence", "keyword_shortcut"))
    if nlu.transcripts:
        times = [event[key] for key in ("started_at", "first_transcript_at", "last_transcript_at", "ended_at")]
        assert times == sorted(times)
        assert datetime.fromisoformat(times[0])
    else:
        assert event["first_transcript_at"] is None
    assert "text" not in event  # LLM follow-ups would use it as conversation context


async def test_skipped_listen_has_the_reason():
    orch = make_orchestrator(FakeNLU(), controls={"skip_listen": [{"button": "x"}]})
    listening = asyncio.ensure_future(orch.listen(timeout=5))
    await asyncio.sleep(0.1)
    orch.control.skip_listen()
    await listening
    assert orch.events[0]["end_reason"] == "skip"


async def test_speech_event_has_the_start_of_the_audio():
    """The device reports it from the thread in which the TTS provider runs."""
    orch = make_orchestrator()
    orch.device = Mock(play_audio_bytes=lambda *args: audio_started())
    orch.tts_provider = Mock(speak=lambda text, **kwargs: orch.device.play_audio_bytes(b"", 16000))
    await orch.say("Hi", animated=False)

    [event] = orch.events
    assert event["type"] == "robot_speech" and event["interrupted"] is False
    assert event["requested_at"] <= event["audio_started_at"] <= event["ended_at"]
    assert "text" not in event
