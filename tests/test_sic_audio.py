"""Audio streams of the device adapters that extend SICAudioStreaming, with fake speakers."""
import importlib
import sys
import threading
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from sic_framework.core import message_python2 as messages

from nardial.turn_log import SpeechTiming


class AudioChunkMessage:
    def __init__(self, waveform, sample_rate, stream_id, is_last=False):
        self.waveform, self.sample_rate, self.stream_id, self.is_last = waveform, sample_rate, stream_id, is_last


class StopAudioMessage:
    def __init__(self, stream_id=None):
        self.stream_id = stream_id


class FakeSpeakers:
    """Remembers the messages. ``report()`` answers from another thread, as SIC does."""

    def __init__(self):
        self.messages = []
        self.finish_at_the_end = True

    def register_callback(self, callback):
        self.callback = callback

    def send_message(self, message):
        self.messages.append(message)
        if self.finish_at_the_end and getattr(message, "is_last", False):
            threading.Thread(target=self.callback, args=(self.state("finished"),)).start()

    def state(self, state):
        return SimpleNamespace(stream_id=self.messages[0].stream_id, state=state)

    def report(self, state):
        thread = threading.Thread(target=self.callback, args=(self.state(state),))
        thread.start()
        thread.join(5)

    @property
    def chunks(self):
        return [message for message in self.messages if isinstance(message, AudioChunkMessage)]

    @property
    def stops(self):
        return [message.stream_id for message in self.messages if isinstance(message, StopAudioMessage)]


@pytest.fixture
def speakers():
    return FakeSpeakers()


# The modules for the NAO that nao.py imports, and what it takes from them
NAOQI_MODULES = {
    "naoqi_leds": ["NaoFadeRGBRequest"],
    "naoqi_motion": ["NaoqiAnimationRequest"],
    "naoqi_motion_recorder": ["NaoqiMotionRecording", "PlayRecording"],
    "naoqi_text_to_speech": ["NaoqiTextToSpeechRequest"],
}


@pytest.fixture(params=[("desktop", "Desktop", "DesktopAdapter"),
                        ("reachy_mini", "ReachyMiniDevice", "ReachyMiniAdapter"),
                        ("nao", "Nao", "NaoAdapter")], ids=["desktop", "reachy_mini", "nao"])
def adapter(request, monkeypatch, speakers):
    name, device_class, adapter_class = request.param
    for message, value in {"AudioChunkMessage": AudioChunkMessage, "StopAudioMessage": StopAudioMessage,
                        "AudioRequest": SimpleNamespace,
                        "AudioPlaybackMessage": SimpleNamespace(STARTED="started")}.items():
        monkeypatch.setattr(messages, message, value, raising=False)
    devices = ModuleType("sic_framework.devices")
    device = ModuleType(f"sic_framework.devices.{name}")
    for module in (devices, device):  # the NAO is imported from the package
        setattr(module, device_class, object)
        monkeypatch.setitem(sys.modules, module.__name__, module)
    for naoqi_module, names in NAOQI_MODULES.items():
        module = ModuleType(f"sic_framework.devices.common_naoqi.{naoqi_module}")
        for message in names:
            setattr(module, message, object)
        monkeypatch.setitem(sys.modules, module.__name__, module)
    for module in ("sic_audio", name):
        monkeypatch.delitem(sys.modules, f"nardial.providers.device.{module}", raising=False)
    module = importlib.import_module(f"nardial.providers.device.{name}")
    adapter = getattr(module, adapter_class)(SimpleNamespace(**{"speaker" if name == "nao" else "speakers": speakers}))
    adapter.setup(Mock())
    return adapter


def test_a_stream_is_sent_in_order_and_logs_the_start_that_the_speakers_report(adapter, speakers):
    speech = SpeechTiming()

    def chunks():
        yield b"11"
        assert speech.event(False)["audio_started_at"] is None  # sent, but not playing yet
        speakers.report("started")
        assert speech.event(False)["audio_started_at"] is not None
        yield b"22"

    with speech:
        adapter.play_audio_stream(chunks(), 16000)

    assert [(chunk.waveform, chunk.is_last) for chunk in speakers.chunks] == [
        (b"11", False), (b"22", False), (b"", True)]
    first_ids = {chunk.stream_id for chunk in speakers.chunks}
    assert len(first_ids) == 1 and speakers.stops == []

    speakers.messages.clear()
    adapter.play_audio_stream([b"33"], 16000)
    assert speakers.chunks[0].stream_id not in first_ids  # the speakers ignore an old ID


def test_no_chunk_is_sent_after_a_stop(adapter, speakers):
    def chunks():
        yield b"11"
        adapter.stop_audio()
        yield b"22"
        raise AssertionError("the stream must have ended")

    adapter.play_audio_stream(chunks(), 16000)
    assert [chunk.waveform for chunk in speakers.chunks] == [b"11"]
    assert speakers.stops == [None]


def test_an_error_in_the_audio_stops_the_stream(adapter, speakers):
    def chunks():
        yield b"11"
        raise ConnectionError("lost")

    with pytest.raises(ConnectionError):
        adapter.play_audio_stream(chunks(), 16000)
    assert speakers.stops == [speakers.chunks[0].stream_id]


def test_a_stream_does_not_wait_forever_for_the_speakers(adapter, speakers):
    speakers.finish_at_the_end = False
    adapter.STREAM_END_MARGIN = 0.05
    adapter.play_audio_stream([b"11"], 16000)
    assert speakers.stops == [speakers.chunks[0].stream_id]
