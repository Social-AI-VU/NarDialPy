"""ElevenLabs and Google TTS providers with a fake SIC service and a fake device."""
import importlib
import json
import sys
import threading
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
from sic_framework.core.message_python2 import SICFailureMessage

from nardial.providers.tts.cacher import TTSCacher

LONG_TEXT = "Dit is de eerste zin van een lang verhaal. Dit is de tweede zin van het verhaal. En dit is de derde."


class FakeService:
    """Stands in for the SIC connector. ``replies`` are used first: a reply, an exception or a function."""

    def __init__(self):
        self.texts = []
        self.timeouts = []
        self.replies = []

    def request(self, request, timeout=100.0):
        self.texts.append(request.text)
        self.timeouts.append(timeout)
        reply = self.replies.pop(0) if self.replies else None
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        return reply or SimpleNamespace(waveform=self.audio(request.text), sample_rate=16000)

    @staticmethod
    def audio(text):
        """Quiet audio that is different for each text."""
        return np.array([100, -200, *text.encode()], dtype=np.int16).tobytes()


class FakeDevice:
    def __init__(self):
        self.played = []
        self.on_play = None

    def play_audio_bytes(self, audio, sample_rate):
        self.played.append(audio)
        if self.on_play:
            self.on_play()


class StoppableDevice(FakeDevice):
    """Blocks while it plays, until it is stopped. The first ``lost_stops`` stops do nothing."""
    supports_audio_streaming = True

    def __init__(self, lost_stops=0):
        super().__init__()
        self.lost_stops = lost_stops
        self.stops = 0
        self.playing = threading.Event()
        self.stopped = threading.Event()

    def play_audio_bytes(self, audio, sample_rate):
        self.stopped.clear()
        self.playing.set()
        super().play_audio_bytes(audio, sample_rate)
        assert self.stopped.wait(5), "nobody stopped the audio"
        self.playing.clear()

    def stop_audio(self):
        assert self.playing.is_set(), "this stop could end the next sentence"
        self.stops += 1
        if self.stops > self.lost_stops:
            self.stopped.set()


def _load(monkeypatch, name, service_name, **attributes):
    package = f"sic_framework.services.{service_name}"
    module = ModuleType(f"{package}.{service_name}")
    vars(module).update(attributes)
    monkeypatch.setitem(sys.modules, "sic_framework.services", ModuleType("sic_framework.services"))
    monkeypatch.setitem(sys.modules, package, ModuleType(package))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.delitem(sys.modules, f"nardial.providers.tts.{name}", raising=False)
    return importlib.import_module(f"nardial.providers.tts.{name}")


@pytest.fixture
def service():
    return FakeService()


@pytest.fixture
def device():
    return FakeDevice()


@pytest.fixture
def make_elevenlabs(monkeypatch, tmp_path, service, device):
    module = _load(monkeypatch, "elevenlabs", "elevenlabs_tts", ElevenLabsTTS=lambda conf: service,
                   ElevenLabsTTSConf=SimpleNamespace, GetElevenLabsSpeechRequest=SimpleNamespace)

    def make(stability=0.5, **kwargs):
        conf = SimpleNamespace(voice_id="v", model_id="eleven_flash_v2_5", speaking_rate=None, stability=stability)
        return module.ElevenLabsTTSProvider(conf, device, tts_cacher=TTSCacher(str(tmp_path / "cache")), **kwargs)
    return make


@pytest.fixture
def make_google(monkeypatch, tmp_path, service, device):
    module = _load(monkeypatch, "google", "google_tts", Text2Speech=lambda conf: service,
                   Text2SpeechConf=SimpleNamespace, GetSpeechRequest=SimpleNamespace)
    keyfile = tmp_path / "key.json"
    keyfile.write_text(json.dumps({}))

    def make(**kwargs):
        return module.GoogleTTSProvider(module.GoogleTTSConf(), device, str(keyfile),
                                        tts_cacher=TTSCacher(str(tmp_path / "cache")), **kwargs)
    return make


@pytest.fixture(params=["elevenlabs", "google"])
def tts(request, service):
    provider = request.getfixturevalue(f"make_{request.param}")()
    service.texts.clear()  # Google makes a first request when it starts
    return provider


@pytest.mark.parametrize("text", ["Heb je zo'n foto van 3,5 meter?", "[laughs] Wat leuk!"])
def test_the_service_gets_the_original_text(tts, service, text):
    tts.speak(text)
    assert service.texts == [text]


def test_a_question_and_a_statement_get_their_own_audio(tts, service, device):
    for text in ("Je komt morgen?", "Je komt morgen.", "Je komt morgen?"):
        tts.speak(text)
    assert service.texts == ["Je komt morgen?", "Je komt morgen."]  # the third one comes from the cache
    assert device.played[0] == device.played[2] != device.played[1]


def test_another_stability_gets_its_own_audio(make_elevenlabs, service):
    make_elevenlabs(stability=0.5).speak("Hallo.")
    make_elevenlabs(stability=0.9).speak("Hallo.")
    assert len(service.texts) == 2


def test_the_cache_has_the_original_audio_after_amplified_speech(tts, service, device):
    tts.speak("Hallo.", amplified=True)
    tts.speak("Hallo.")
    assert len(service.texts) == 1
    assert device.played[0] != device.played[1] == service.audio("Hallo.")


def test_cancel_stops_the_remaining_chunks_but_not_the_next_sentence(make_elevenlabs, service, device):
    tts = make_elevenlabs()
    device.on_play = tts.cancel
    tts.speak(LONG_TEXT)
    assert len(service.texts) == len(device.played) == 1

    device.on_play = None
    device.played.clear()
    tts.speak(LONG_TEXT)
    assert len(device.played) == 3


def test_cancel_during_the_request_prevents_playback(tts, service, device):
    service.replies = [tts.cancel]
    tts.speak("Hallo.")
    assert device.played == []
    tts.speak("Hallo.")
    assert len(device.played) == 1


def test_a_new_sentence_waits_until_the_cancelled_one_has_ended(tts, service, device):
    playing, finish = threading.Event(), threading.Event()

    def block():
        playing.set()
        finish.wait(5)

    device.on_play = block
    first = threading.Thread(target=tts.speak, args=("Eerste.",))
    second = threading.Thread(target=tts.speak, args=("Tweede.",))
    first.start()
    assert playing.wait(5)
    tts.cancel()
    second.start()
    second.join(0.2)
    assert service.texts == ["Eerste."] and len(device.played) == 1

    finish.set()
    first.join(5)
    second.join(5)
    assert device.played == [service.audio("Eerste."), service.audio("Tweede.")]


@pytest.mark.parametrize("lost_stops", [0, 2])
def test_cancel_stops_the_device_and_the_next_sentence_plays(make_elevenlabs, service, lost_stops):
    """A stop can arrive before the audio that it must stop. Then it is sent again."""
    tts = make_elevenlabs()
    device = tts._device = StoppableDevice(lost_stops)
    for text in (LONG_TEXT, "Hallo."):
        device.stops = 0
        speaking = threading.Thread(target=tts.speak, args=(text,), daemon=True)
        speaking.start()
        assert device.playing.wait(5)
        tts.cancel()
        speaking.join(5)
        assert not speaking.is_alive()
        assert device.stops == lost_stops + 1
    assert len(device.played) == 2 and device.played[1] == service.audio("Hallo.")


def test_cancel_leaves_the_device_alone_when_the_speech_is_not_playing(tts, service):
    device = tts._device = StoppableDevice()
    service.replies = [tts.cancel]  # during the request
    tts.speak("Hallo.")
    tts.cancel()
    assert device.stops == 0 and device.played == []


@pytest.mark.parametrize("failure", [SICFailureMessage("unknown voice"), TimeoutError("too late")])
def test_speech_continues_after_a_failure(tts, service, device, caplog, tmp_path, failure):
    service.replies = [failure]
    tts.speak(LONG_TEXT)
    assert len(service.texts) == 1  # the rest of the text is skipped too
    assert device.played == [] and not list(tmp_path.rglob("*.wav"))
    assert [record.levelname for record in caplog.records if "skipping" in record.message] == ["ERROR"]

    tts.speak("Hallo.")
    assert device.played == [service.audio("Hallo.")]


def test_the_time_limit_can_be_changed(make_elevenlabs, make_google, service):
    make_elevenlabs().speak("Een.")
    make_elevenlabs(timeout=3).speak("Twee.")
    make_google(timeout=4).speak("Drie.")
    assert service.timeouts == [10.0, 3, 4, 4]


@pytest.mark.parametrize("failure, text", [(SICFailureMessage("invalid key"), "invalid key"),
                                           (TimeoutError(), "10.0 seconds")])
def test_google_gives_a_clear_error_when_it_cannot_start(make_google, service, failure, text):
    service.replies = [failure]
    with pytest.raises(RuntimeError, match=text):
        make_google()


def test_long_sentences_are_not_split_inside_a_number(make_elevenlabs):
    split = make_elevenlabs()._split_text
    for length in range(40, 90):
        text = ("woord " * 20)[:length] + " van 3,5 meter hoog en daarna nog een heel stuk zonder leestekens"
        assert any("3,5" in chunk for chunk in split(text))
