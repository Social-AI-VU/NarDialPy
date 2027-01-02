import hashlib
import logging
import re
import wave
from itertools import chain
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from typing import Iterator, NamedTuple, Optional, Union

from sic_framework.core.message_python2 import SICFailureMessage, StopAudioMessage
from sic_framework.services.tts import TTS, RegisterVoiceRequest, TTSConf, TTSRequest

from nardial.private_folder import keep_out_of_git
from nardial.providers.device import DeviceAdapter
from nardial.providers.device.playback import Playback
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.tts.sic_tts import SICTTSProvider

logger = logging.getLogger(__name__)


class _Voice(NamedTuple):
    """A recording of a voice, and the exact words in it."""
    audio: bytes
    sample_rate: int
    transcript: str

    @property
    def fingerprint(self) -> str:
        """The same for the same recording and words, whatever the name of the voice is."""
        return hashlib.sha256(f"{self.sample_rate}\n{self.transcript}\n".encode("utf-8") + self.audio).hexdigest()


class _SpeechStream:
    """One request to the speech service, and its audio while it arrives."""

    # For the whole text. The time limits for the audio are in pieces().
    REQUEST_LIMIT = 180.0

    def __init__(self, tts: TTS, request: TTSRequest, speech: Playback, timeout: float):
        self.speech = speech
        self.sample_rate = None  # known when the first piece is there
        self.error: Optional[str] = None
        self._tts = tts
        self._request = request
        self._timeout = timeout
        self._queue = Queue()  # pieces of audio, and None at the end
        self._ended = Event()
        self._stopped = False
        self._reply = None
        self._replied = Event()  # there is a reply, or there will not be one

    def start(self) -> None:
        # On another thread, because request() only returns when all audio has been made
        Thread(target=self._wait_for_reply, name="tts-request", daemon=True).start()

    def _wait_for_reply(self) -> None:
        try:
            reply = self._tts.request(self._request, timeout=self.REQUEST_LIMIT)
            if isinstance(reply, SICFailureMessage):
                self._fail(reply.message)
            elif reply.error:
                self._fail(reply.error)
            elif not reply.stopped:
                self._reply = reply
                return  # the last piece can still be on its way
        except Exception as e:
            self._fail(f"{type(e).__name__}: {e}")
        finally:
            self._replied.set()

    def _fail(self, error: str) -> None:
        self.error = self.error or error
        # Without an answer of the service, no last piece comes
        self._end()

    def _end(self) -> None:
        self._ended.set()
        self._queue.put(None)

    def on_chunk(self, chunk) -> None:
        """Receive a piece of any request. Called from the thread of the connector."""
        if chunk.stream_id != self._request.stream_id:
            return
        if chunk.waveform:
            self.sample_rate = self.sample_rate or chunk.sample_rate
            self._queue.put(chunk.waveform)
        if chunk.is_last:
            self._end()

    def stop(self) -> None:
        """End the audio, and the work of the service if it is not ready. Can be called from any thread."""
        if self._stopped:
            return
        self._stopped = True
        self._end()
        if not self._replied.is_set():
            # This may arrive before the request, because the service remembers it
            self._tts.send_message(StopAudioMessage(self._request.stream_id))

    def pieces(self) -> Iterator[bytes]:
        """Give each piece of audio when it arrives. Stops the request when the next one takes too long."""
        while True:
            try:
                piece = self._queue.get(timeout=self._timeout)
            except Empty:
                self.error = self.error or f"No audio for {self._timeout} seconds"
                self.stop()
                return
            if piece is None or self._stopped:
                return
            yield piece

    def wait_for_end(self, seconds: float) -> None:
        """Wait at most ``seconds``, or shorter if all audio has arrived or the request was stopped."""
        self._ended.wait(seconds)

    def get_reply(self):
        """Return the reply with all audio, or None if the audio is not complete. Does not wait after a stop."""
        if not self._stopped and not self._replied.wait(self._timeout):
            self.error = self.error or "The speech service sent audio, but no reply"
        return self._reply


class LocalTTSProvider(SICTTSProvider):
    """
    Speaks with voices on your own server, through the ``TTS`` service of SIC.

    Each voice is two files with the same name in ``voices_path``: a recording (``robin.wav``, 16-bit mono, about 10
    seconds) and its exact words (``robin.txt``). The name of the files is the name of the voice.

    On a device that can stream audio, the robot starts to speak while the rest is still being made. On other devices,
    and with ``amplified=True``, it waits for the complete audio.

    Args:
        conf (TTSConf): ``provider`` and ``voice`` are needed. The voice is for text without an own voice.
        device (DeviceAdapter): Plays the audio.
        ip (str): The machine that runs the service.
        voices_path (str | Path): The folder with the voices.
        tts_cacher (TTSCacher): Stores the audio. By default in the folder ``tts_cache``.
        timeout (float): Seconds to wait for the first audio, and then for each next piece. After that the text is
            skipped. A value above 10 has no effect, because the service itself never waits longer than 10 seconds.
        start_delay (float): Seconds to wait after the first audio before it plays. By default it plays at once. A
            higher value, such as 0.2, can prevent gaps in the sound on a slow network, or when the server is busy.

    Raises:
        ValueError: If a voice in the folder cannot be used, or the voice of ``conf`` is not there.
        RuntimeError: If the service cannot use a voice.
    """

    # The service itself stops after 30 seconds
    REGISTRATION_LIMIT = 45.0
    # The server makes at most about 80 seconds of speech for one request, and then stops without an error.
    MAX_TEXT_LENGTH = 400

    _SENTENCE_END = re.compile(r"""[.!?…]+["'”’»)\]]*\s+|\n\s*""")

    def __init__(self, conf: TTSConf, device: DeviceAdapter, ip: str = "localhost",
                 voices_path: Union[str, Path] = "voices", tts_cacher: TTSCacher = None, timeout: float = 10.0,
                 start_delay: float = 0.0):
        super().__init__(device, tts_cacher, timeout)
        self._conf = conf
        self._start_delay = start_delay
        self._stream: Optional[_SpeechStream] = None  # the request that is running

        # First, so that the recordings are also protected when something below fails
        keep_out_of_git(voices_path, ["*.[wW][aA][vV]"])
        self._voices = self._read_voices(Path(voices_path))
        self._check_voice(conf.voice)

        self._tts = TTS(ip=ip, conf=conf)
        self._tts.register_callback(self._on_chunk)
        for name, voice in self._voices.items():
            self._register_voice(name, voice)

    @staticmethod
    def _read_voices(folder: Path) -> dict[str, _Voice]:
        if not folder.is_dir():
            raise ValueError(f"The folder with voices does not exist: {folder.absolute()}")
        voices = {}
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() != ".wav" or path.name.startswith("."):
                continue
            text_path = path.with_suffix(".txt")
            if not text_path.is_file():
                raise ValueError(f"{path} has no text file. Put the exact words of the recording in {text_path.name}")
            try:
                transcript = text_path.read_text(encoding="utf-8-sig").strip()  # Notepad can add a BOM
            except UnicodeDecodeError as e:
                raise ValueError(f"{text_path} is not UTF-8 text. Save it again with the encoding UTF-8") from e
            if not transcript:
                raise ValueError(f"{text_path} is empty. It must have the exact words of the recording")
            try:
                with wave.open(str(path), "rb") as recording:
                    is_usable = recording.getsampwidth() == 2 and recording.getnchannels() == 1
                    audio, sample_rate = recording.readframes(recording.getnframes()), recording.getframerate()
            except (wave.Error, EOFError):
                is_usable = False
            if not is_usable:
                raise ValueError(f"{path} is not a 16-bit mono WAV file")
            voices[path.stem] = _Voice(audio, sample_rate, transcript)
        return voices

    def _check_voice(self, name) -> None:
        if name not in self._voices:
            raise ValueError(f"There is no local voice {name!r}. These voices exist: {', '.join(self._voices) or 'none'}")

    def _register_voice(self, name: str, voice: _Voice) -> None:
        request = RegisterVoiceRequest(name, voice.audio, voice.sample_rate, voice.transcript)
        try:
            reply = self._tts.request(request, timeout=self.REGISTRATION_LIMIT)
        except TimeoutError as e:
            raise RuntimeError(f"The voice {name!r} cannot be used: no answer within {self.REGISTRATION_LIMIT} "
                               f"seconds") from e
        error = reply.message if isinstance(reply, SICFailureMessage) else reply.error
        if error:
            raise RuntimeError(f"The voice {name!r} cannot be used: {error}")
        logger.info("Local voice %r is ready", name)

    def _validate_and_normalize_voice_settings(self, voice_settings):
        if voice_settings is None:
            return {}
        if not isinstance(voice_settings, dict):
            raise ValueError("Local TTS voice_settings must be an object")
        unknown = set(voice_settings.keys()) - {"voice", "seed"}
        if unknown:
            raise ValueError(f"Unsupported local TTS voice_settings fields: {sorted(unknown)}")
        if "voice" in voice_settings:
            if not isinstance(voice_settings["voice"], str):
                raise ValueError("Local TTS voice_settings.voice must be string")
            self._check_voice(voice_settings["voice"])
        if "seed" in voice_settings and type(voice_settings["seed"]) is not int:  # True is an int too
            raise ValueError("Local TTS voice_settings.seed must be a whole number")
        return voice_settings

    def speak(self, text: str, amplified: bool = False, always_regenerate: bool = False, voice_settings=None,
              **kwargs) -> None:
        voice_settings = self._validate_and_normalize_voice_settings(voice_settings)
        voice = voice_settings.get("voice", self._conf.voice)
        seed = voice_settings.get("seed")
        with self._speaking() as speech:
            for part in self._split_text(text):
                tts_key = self._tts_cacher.make_tts_key({
                    "key_version": self.CACHE_KEY_VERSION,
                    "text": self._tts_cacher.normalize_text(part),
                    "tts_service": "SIC_TTS",
                    "provider": self._conf.provider,
                    "model": self._conf.model,
                    "sample_rate": self._conf.sample_rate,
                    "seed": seed,
                    "voice": self._voices[voice].fingerprint,
                })
                # In pieces for every device, because the time limit is for each piece
                request = TTSRequest(part, voice=voice, seed=seed, stream=True)
                if not self._say_chunk(tts_key, request, speech, amplified, always_regenerate):
                    return

    def _say_new(self, tts_key: str, request: TTSRequest, speech: Playback, amplified: bool) -> bool:
        stream = self._stream = _SpeechStream(self._tts, request, speech, self._timeout)
        # After setting _stream, so that a cancel() is seen here or reaches the stream
        if speech.cancelled:
            return False
        play_live = Playback.can_stop(self._device) and not amplified  # amplifying needs the complete audio
        try:
            stream.start()
            pieces = stream.pieces()
            first = next(pieces, None)
            if first is not None and play_live:
                stream.wait_for_end(self._start_delay)
                speech.play_stream(chain([first], pieces), stream.sample_rate)
            else:
                for _ in pieces:  # the reply has all audio, so this only keeps the time limit
                    pass
            reply = stream.get_reply()
        finally:
            stream.stop()

        if reply is None:
            if not speech.cancelled:
                logger.error("No complete speech, skipping: %r. %s", request.text, stream.error)
            return False
        if reply.waveform:  # there is none for a text with only emojis
            # Also after a cancel: the sentence is usually repeated after a pause
            self._tts_cacher.save_audio_file(tts_key, reply.waveform, reply.sample_rate)
            if not play_live:
                return self._play(reply.waveform, reply.sample_rate, speech, amplified)
        return not speech.cancelled

    def _on_chunk(self, chunk) -> None:
        stream = self._stream
        if stream is not None:
            stream.on_chunk(chunk)

    def cancel(self) -> None:
        """Stop the latest ``speak`` call: its sound, and the work of the service."""
        super().cancel()
        stream = self._stream
        if stream is not None and stream.speech.cancelled:
            stream.stop()

    def close(self) -> None:
        self._tts.stop_component()

    @classmethod
    def _split_text(cls, text: str) -> list[str]:
        """Split a long text at the end of a sentence. Parts are as long as possible, because that sounds better."""
        parts = []
        start = end = 0
        for sentence_end in chain((match.end() for match in cls._SENTENCE_END.finditer(text)), [len(text)]):
            if sentence_end - start > cls.MAX_TEXT_LENGTH and end > start:
                parts.append(text[start:end].strip())
                start = end
            end = sentence_end
        return [*parts, text[start:].strip()]
