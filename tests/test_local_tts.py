"""LocalTTSProvider with a fake TTS service and fake devices."""
import importlib
import sys
import threading
import time
import wave
from types import ModuleType, SimpleNamespace

import pytest
from sic_framework.core import message_python2 as messages

from nardial.providers.tts import _amplify_audio
from nardial.providers.tts.cacher import TTSCacher

RATE = 1000
PIECES = [b"\x01\x00" * 10, b"\x02\x00" * 10, b"\x03\x00" * 10]
AUDIO = b"".join(PIECES)


class RegisterVoiceRequest:
    def __init__(self, name, waveform, sample_rate, transcript):
        self.name, self.waveform, self.sample_rate, self.transcript = name, waveform, sample_rate, transcript


class TTSRequest:
    count = 0

    def __init__(self, text, voice=None, stream=False, seed=None):
        self.text, self.voice, self.stream, self.seed = text, voice, stream, seed
        TTSRequest.count += 1
        self.stream_id = f"stream-{TTSRequest.count}"


class StopAudioMessage:
    def __init__(self, stream_id=None):
        self.stream_id = stream_id


class FakeService:
    """Stands in for the SIC connector. ``script`` tells what to do for each request.

    A step is a piece of audio, an Event or a number of seconds to wait for, or a text: the error that ends it.
    """

    def __init__(self):
        self.script = PIECES
        self.voices, self.requests, self.replies = [], [], []
        self.registration_error = None
        self._stops = {}

    def register_callback(self, callback):
        self._callback = callback

    def send_message(self, message):
        self._stop_event(message.stream_id).set()

    def _stop_event(self, stream_id):
        return self._stops.setdefault(stream_id, threading.Event())

    def is_stopped(self, request):
        return self._stop_event(request.stream_id).is_set()

    def request(self, request, timeout=100.0):
        if isinstance(request, RegisterVoiceRequest):
            self.voices.append(request)
            return SimpleNamespace(error=self.registration_error)
        self.requests.append(request)
        audio, error = b"", None
        for step in self.script:
            if isinstance(step, str):
                error = step
                break
            if isinstance(step, Exception):
                raise step
            if isinstance(step, bytes):
                audio += step
                self._send(request, step)
            else:
                self._wait(request, step)
            if self.is_stopped(request):
                break
        self._send(request, b"", is_last=True)
        reply = SimpleNamespace(waveform=audio, sample_rate=RATE if audio else None, error=error,
                                stopped=self.is_stopped(request))
        self.replies.append(reply)
        return reply

    def _wait(self, request, step):
        end = time.monotonic() + (5 if isinstance(step, threading.Event) else step)
        while time.monotonic() < end and not self.is_stopped(request):
            if isinstance(step, threading.Event) and step.is_set():
                return
            time.sleep(0.002)

    def _send(self, request, audio, is_last=False):
        for stream_id, piece in (("of-another-request", b"\x09\x09"), (request.stream_id, audio)):
            self._callback(SimpleNamespace(stream_id=stream_id, waveform=piece, sample_rate=RATE, is_last=is_last))


class PlainDevice:
    """Cannot stream or stop."""

    def __init__(self):
        self.played = []

    def play_audio_bytes(self, audio, sample_rate):
        assert sample_rate == RATE
        self.played.append(audio)


class StreamingDevice(PlainDevice):
    supports_audio_streaming = True

    def __init__(self):
        super().__init__()
        self.streamed = []
        self.started = threading.Event()
        self.silent = threading.Event()  # clear it to keep playing after the last piece
        self.silent.set()

    def play_audio_stream(self, chunks, sample_rate):
        assert sample_rate == RATE
        self.streamed.append(b"")
        for chunk in chunks:
            self.streamed[-1] += chunk
            self.started.set()
        assert self.silent.wait(5), "nobody stopped the audio"

    def stop_audio(self):
        self.silent.set()


def add_voice(folder, name, sample=7, words="Hallo, ik ben Robin.", channels=1, encoding="utf-8"):
    folder.mkdir(exist_ok=True)
    with wave.open(str(folder / f"{name}.wav"), "wb") as recording:
        recording.setnchannels(channels)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(bytes([sample, 0]) * 100 * channels)
    if words is not None:
        (folder / f"{name}.txt").write_text(words, encoding=encoding)


@pytest.fixture
def service():
    return FakeService()


@pytest.fixture
def voices(tmp_path):
    add_voice(tmp_path / "voices", "robin")
    return tmp_path / "voices"


@pytest.fixture
def make_tts(monkeypatch, tmp_path, service, voices):
    package = ModuleType("sic_framework.services.tts")
    vars(package).update(TTS=lambda ip, conf: service, TTSConf=SimpleNamespace, TTSRequest=TTSRequest,
                         RegisterVoiceRequest=RegisterVoiceRequest)
    monkeypatch.setitem(sys.modules, "sic_framework.services", ModuleType("sic_framework.services"))
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setattr(messages, "StopAudioMessage", StopAudioMessage, raising=False)
    monkeypatch.delitem(sys.modules, "nardial.providers.tts.local", raising=False)
    module = importlib.import_module("nardial.providers.tts.local")

    def make(device=None, sample_rate=None, **kwargs):
        conf = SimpleNamespace(provider="local", voice="robin", model=None, sample_rate=sample_rate)
        return module.LocalTTSProvider(conf, device or StreamingDevice(), voices_path=voices,
                                       tts_cacher=TTSCacher(str(tmp_path / "cache")),
                                       **{"timeout": 5, **kwargs})
    return make


def speak_on_thread(tts, text="Hallo."):
    thread = threading.Thread(target=tts.speak, args=(text,), daemon=True)
    thread.start()
    return thread


def wait_until(condition):
    end = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < end, "this took too long"
        time.sleep(0.002)


def assert_next_sentence_works(tts, service):
    """The cache must be empty for 'Hallo.', and a new request must give the complete audio."""
    service.script = PIECES
    before = len(service.requests)
    tts._device.streamed.clear()
    tts.speak("Hallo.")
    assert len(service.requests) == before + 1
    assert tts._device.streamed == [AUDIO]


def test_the_sound_starts_before_all_audio_is_made_and_the_second_time_comes_from_the_cache(make_tts, service):
    device, finish = StreamingDevice(), threading.Event()
    service.script = [PIECES[0], finish, *PIECES[1:]]
    tts = make_tts(device)
    speaking = speak_on_thread(tts)
    assert device.started.wait(5)
    assert service.replies == []
    finish.set()
    speaking.join(5)
    assert device.streamed == [AUDIO]

    tts.speak("Hallo.")
    assert len(service.requests) == 1
    assert device.played == [AUDIO]


def test_the_start_delay_collects_audio_but_does_not_hold_up_a_short_sentence(make_tts, service):
    assert make_tts()._start_delay == 0  # by default the sound starts at once
    device = StreamingDevice()
    tts = make_tts(device, start_delay=0.3)
    service.script = [PIECES[0], 5.0]
    speaking = speak_on_thread(tts)
    assert not device.started.wait(0.15)
    assert device.started.wait(5)
    tts.cancel()
    speaking.join(5)

    tts._start_delay = 30
    service.script = PIECES
    speaking = speak_on_thread(tts, "Kort.")
    speaking.join(5)
    assert not speaking.is_alive()


def test_the_cache_follows_the_recording_and_not_the_name_of_the_voice(make_tts, service, voices):
    make_tts().speak("Hallo.")
    add_voice(voices, "robin", sample=8)
    add_voice(voices, "opa", sample=7)  # the recording that robin had
    tts = make_tts()
    tts.speak("Hallo.", voice_settings={"voice": "opa"})
    assert len(service.requests) == 1
    tts.speak("Hallo.")
    assert len(service.requests) == 2


def test_a_seed_and_a_sample_rate_give_new_audio(make_tts, service):
    make_tts().speak("Hallo.")
    make_tts().speak("Hallo.", voice_settings={"seed": 3})
    make_tts(sample_rate=8000).speak("Hallo.")
    assert [request.seed for request in service.requests] == [None, 3, None]


@pytest.mark.parametrize("script", [[5.0], [PIECES[0], 5.0]], ids=["before the audio", "during the audio"])
def test_cancel_ends_the_sentence_at_once_and_stops_the_service(make_tts, service, script):
    device = StreamingDevice()
    tts = make_tts(device)
    service.script = script
    if len(script) == 2:
        device.silent.clear()
    speaking = speak_on_thread(tts)
    if len(script) == 2:
        assert device.started.wait(5)
    else:
        wait_until(lambda: service.requests)
    tts.cancel()
    speaking.join(1)
    assert not speaking.is_alive()
    wait_until(lambda: service.replies)
    assert service.replies[0].stopped
    assert_next_sentence_works(tts, service)


def test_cancel_just_before_the_request(make_tts, service, monkeypatch):
    tts = make_tts()
    load = tts._tts_cacher.load_audio_file
    monkeypatch.setattr(tts._tts_cacher, "load_audio_file", lambda key: (tts.cancel(), load(key))[1])
    tts.speak("Hallo.")
    assert service.requests == [] and tts._device.streamed == []


def test_complete_audio_is_saved_when_a_pause_stops_the_sound(make_tts, service):
    device = StreamingDevice()
    device.silent.clear()
    tts = make_tts(device)
    speaking = speak_on_thread(tts)
    wait_until(lambda: tts._stream is not None and tts._stream._replied.is_set())
    assert device.started.wait(5)
    tts.cancel()
    speaking.join(5)
    tts.speak("Hallo.")
    assert len(service.requests) == 1 and device.played == [AUDIO]


@pytest.mark.parametrize("script, error", [
    ([PIECES[0], "the connection broke"], "the connection broke"),
    ([ConnectionError("no Redis")], "no Redis"),
    ([5.0], "No audio for 0.2 seconds"),
    ([PIECES[0], 5.0], "No audio for 0.2 seconds"),
])
@pytest.mark.parametrize("device_class", [StreamingDevice, PlainDevice])
def test_speech_continues_after_an_error(make_tts, service, caplog, script, error, device_class):
    tts = make_tts(device_class(), timeout=0.2)
    service.script = script
    tts.speak("Hallo. " * 100)
    assert len(service.requests) == 1  # the rest of the text is skipped too
    errors = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert len(errors) == 1 and error in errors[0]
    assert tts._device.played == []  # a device that cannot stream never plays a part of a sentence
    if error.startswith("No audio"):
        assert service.is_stopped(service.requests[0])

    service.script = PIECES
    tts.speak(service.requests[0].text)
    assert len(service.requests) == 2  # nothing was saved
    assert (tts._device.played or tts._device.streamed[-1:]) == [AUDIO]


@pytest.mark.parametrize("device_class", [StreamingDevice, PlainDevice])
def test_a_long_sentence_is_not_cut_off(make_tts, service, device_class):
    tts = make_tts(device_class(), timeout=0.3)
    service.script = [step for piece in PIECES * 2 for step in (0.1, piece)]
    tts.speak("Hallo.")
    assert (tts._device.played or tts._device.streamed) == [AUDIO * 2]


def test_a_device_without_streaming_and_amplified_speech_get_the_complete_audio(make_tts):
    plain, streaming = PlainDevice(), StreamingDevice()
    make_tts(plain).speak("Hallo.")
    assert plain.played == [AUDIO]
    make_tts(streaming).speak("Hallo.", amplified=True, always_regenerate=True)
    assert streaming.played == [_amplify_audio(AUDIO)] and streaming.streamed == []


def test_a_text_with_only_emojis_is_not_an_error(make_tts, service, caplog):
    tts = make_tts()
    service.script = []  # the service has nothing to say
    tts.speak("\U0001F600")
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    assert tts._device.streamed == [] and tts._tts_cacher.tts_cache == {}


def test_all_voices_are_registered_with_their_words(make_tts, service, voices):
    add_voice(voices, "opa", words="Zo’n één.\n", encoding="utf-8-sig")  # Notepad can add a BOM
    make_tts()
    assert [(voice.name, voice.transcript) for voice in service.voices] == [
        ("opa", "Zo’n één."), ("robin", "Hallo, ik ben Robin.")]
    assert len(service.voices[0].waveform) == 200 and service.voices[0].sample_rate == 16000


@pytest.mark.parametrize("voice, error", [({"words": None}, "no text file"), ({"channels": 2}, "16-bit mono")])
def test_a_wrong_recording_gives_a_clear_error_and_stays_out_of_git(make_tts, service, voices, voice, error):
    add_voice(voices, "opa", **voice)
    with pytest.raises(ValueError, match=f"opa.*{error}"):
        make_tts()
    assert service.voices == []
    assert "[wW][aA][vV]" in (voices / ".gitignore").read_text()


def test_the_start_fails_when_the_service_cannot_use_a_voice(make_tts, service):
    service.registration_error = "the recording is too short"
    with pytest.raises(RuntimeError, match="robin.*too short"):
        make_tts()


@pytest.mark.parametrize("settings, error", [({"voice": "oma"}, "'oma'.*robin"), ({"speed": 2}, "speed"),
                                             ({"seed": "3"}, "seed"), ({"seed": True}, "seed"), ("opa", "object")])
def test_wrong_voice_settings_give_a_clear_error(make_tts, settings, error):
    with pytest.raises(ValueError, match=error):
        make_tts().speak("Hallo.", voice_settings=settings)


def test_a_long_text_is_split_at_the_end_of_a_sentence(make_tts, service):
    text = "".join(f"Hek {number} is 3,5 meter hoog, zei ze. \"Echt waar?\" Ja!\nNou, goed... " for number in range(15))
    make_tts().speak(text)
    parts = [request.text for request in service.requests]
    assert " ".join(parts).split() == text.split()
    assert len(parts) == 3 and all(len(part) <= 400 for part in parts)
    assert all(part[-1] in '.!?"' for part in parts)

    service.requests.clear()
    for text in ("Een kort verhaal. " * 20, "een lange zin, zonder einde, " * 20):
        make_tts().speak(text)
    assert len(service.requests) == 2
