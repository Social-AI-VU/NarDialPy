"""Playing audio files while the session keeps running, with a fake device."""
import asyncio
import threading
import wave
from unittest.mock import Mock

import pytest

from nardial.interaction_orchestrator import InteractionConfig, InteractionOrchestrator
from nardial.turn_log import audio_started


class FakeDevice:
    """Plays until ``ended`` is set."""

    def __init__(self):
        self.plays = 0
        self.playing = threading.Event()
        self.ended = threading.Event()

    def play_audio_bytes(self, audio, sample_rate):
        assert not self.playing.is_set(), "two sounds at the same time"
        self.ended.clear()
        self.plays += 1
        audio_started()
        self.playing.set()
        assert self.ended.wait(5), "the audio did not end"
        self.playing.clear()


class StoppableDevice(FakeDevice):
    """The first ``lost_stops`` stops do nothing, like a stop that arrives before its audio."""
    supports_audio_streaming = True

    def __init__(self, lost_stops=0):
        super().__init__()
        self.lost_stops = lost_stops

    def stop_audio(self):
        if self.lost_stops:
            self.lost_stops -= 1
        else:
            self.ended.set()


@pytest.fixture
def audio_file(tmp_path):
    path = tmp_path / "sound.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 100)
    return str(path)


def make_orchestrator(device, controls=None):
    orch = object.__new__(InteractionOrchestrator)  # __init__ sets up logging and SIC services
    orch.set_interaction_conf(InteractionConfig(controls=controls))
    orch.device = device
    orch.logger = Mock()
    orch._log_queue = None
    orch.events = []
    orch.on_turn_event = orch.events.append
    return orch


async def wait_for(condition):
    async def poll():
        while not condition():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(poll(), 3)


async def test_the_session_keeps_running_while_a_file_plays(audio_file):
    device = FakeDevice()
    orch = make_orchestrator(device)
    playing = asyncio.create_task(orch.play_audio_async(audio_file))
    await wait_for(device.playing.is_set)  # only possible when the event loop is free
    assert not playing.done()
    device.ended.set()
    await asyncio.wait_for(playing, 3)
    [event] = orch.events
    assert event["interrupted"] is False
    assert event["requested_at"] <= event["audio_started_at"] <= event["ended_at"]


@pytest.mark.parametrize("lost_stops", [0, 2])
async def test_a_pause_stops_the_file_and_it_plays_again_after_resume(audio_file, lost_stops):
    device = StoppableDevice(lost_stops)
    orch = make_orchestrator(device, {"start_paused": False})
    try:
        playing = asyncio.create_task(orch.play_audio_async(audio_file))
        await wait_for(device.playing.is_set)
        orch.control.pause()
        await wait_for(lambda: orch.events)
        assert not device.playing.is_set()  # logged when it was silent
        await asyncio.sleep(0.05)
        assert device.plays == 1 and not playing.done()

        orch.control.resume()
        await wait_for(device.playing.is_set)
        device.ended.set()
        await asyncio.wait_for(playing, 3)
        assert device.plays == 2
        assert [event["interrupted"] for event in orch.events] == [True, False]
    finally:
        await orch.stop_controls()


async def test_a_device_that_cannot_stop_finishes_the_file_once_and_waits_for_resume(audio_file):
    device = FakeDevice()
    orch = make_orchestrator(device, {"start_paused": False})
    try:
        playing = asyncio.create_task(orch.play_audio_async(audio_file))
        await wait_for(device.playing.is_set)
        orch.control.pause()
        device.ended.set()
        await wait_for(lambda: orch.events)
        await asyncio.sleep(0.05)
        assert not playing.done()  # the next move must not start during the pause

        orch.control.resume()
        await asyncio.wait_for(playing, 3)
        assert device.plays == 1
        assert [event["interrupted"] for event in orch.events] == [False]
    finally:
        await orch.stop_controls()


async def test_ending_the_session_stops_the_file(audio_file):
    device = StoppableDevice()
    orch = make_orchestrator(device)
    playing = asyncio.create_task(orch.play_audio_async(audio_file))
    await wait_for(device.playing.is_set)
    playing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await playing
    assert not device.playing.is_set()
    assert orch.events[0]["interrupted"] is True
