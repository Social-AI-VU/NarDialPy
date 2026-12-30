import logging
from contextlib import contextmanager
from threading import Event, Lock, Thread

from sic_framework.core.message_python2 import SICFailureMessage

from nardial.providers.device import DeviceAdapter
from nardial.providers.tts import TTSProvider, _amplify_audio, _read_wav_bytes
from nardial.providers.tts.cacher import TTSCacher

logger = logging.getLogger(__name__)


class _Speech:
    """One ``speak`` call."""

    def __init__(self):
        self.stop = Event()  # set by cancel()
        self.is_playing = False
        self.played = Event()  # set when the piece of audio that is playing has returned


class SICTTSProvider(TTSProvider):
    """
    What the TTS providers that use a SIC speech service have in common: caching, cancelling and failures.

    A subclass sets ``self._tts`` to its SIC connector. Its ``speak()`` does everything inside
    ``with self._speaking() as speech`` and calls :meth:`_say_chunk` for each piece of text.

    Args:
        device (DeviceAdapter): Plays the audio.
        tts_cacher (TTSCacher): Stores the audio. By default in the folder ``tts_cache``.
        timeout (float): Seconds to wait for the audio of one request. After that the request counts as failed.
    """

    # Part of the cache key. Raise it when older cached audio must not be used anymore.
    CACHE_KEY_VERSION = 2

    # A stop can overtake the audio on its way to the device, so cancel() repeats it until the audio has stopped.
    STOP_INTERVAL = 0.1
    STOP_TIMEOUT = 2.0

    def __init__(self, device: DeviceAdapter, tts_cacher: TTSCacher = None, timeout: float = 10.0):
        self._device = device
        self._tts_cacher = tts_cacher or TTSCacher()
        self._timeout = timeout
        self._speak_lock = Lock()
        self._speech = _Speech()
        self._playback_lock = Lock()  # protects is_playing, and keeps a late stop away from the next audio

    def cancel(self) -> None:
        """Stop the latest ``speak`` call: nothing new starts, and audio that is playing stops.

        On a device without ``supports_audio_streaming``, the piece of audio that is playing finishes.
        """
        speech = self._speech
        if speech.stop.is_set():
            return
        speech.stop.set()
        if getattr(self._device, "supports_audio_streaming", False) and self._stop_device(speech):
            Thread(target=self._repeat_stop, args=(speech,), name="tts-stop", daemon=True).start()

    def _stop_device(self, speech: _Speech) -> bool:
        """Stop the device if it plays this speech. Return False when it does not."""
        with self._playback_lock:
            if speech.is_playing:
                self._device.stop_audio()
            return speech.is_playing

    def _repeat_stop(self, speech: _Speech) -> None:
        for _ in range(round(self.STOP_TIMEOUT / self.STOP_INTERVAL)):
            if speech.played.wait(self.STOP_INTERVAL) or not self._stop_device(speech):
                return
        logger.warning("The device did not stop the audio within %s seconds", self.STOP_TIMEOUT)

    def _play(self, speech: _Speech, audio: bytes, sample_rate: int) -> bool:
        """Play audio, unless the speech was cancelled. Return False when the rest must not be spoken."""
        with self._playback_lock:
            if speech.stop.is_set():
                return False
            speech.played.clear()
            speech.is_playing = True
        try:
            self._device.play_audio_bytes(audio, sample_rate)
        finally:
            with self._playback_lock:
                speech.is_playing = False
                speech.played.set()
        return not speech.stop.is_set()

    @contextmanager
    def _speaking(self):
        """Wait until the previous ``speak`` call has ended, and give this one its own stop flag."""
        # Set before waiting for the lock, so that cancel() also reaches a call that is still waiting.
        speech = self._speech = _Speech()
        with self._speak_lock:
            yield speech

    def _request_speech(self, request):
        """Return the reply with the audio, or None when the request failed. The error is logged."""
        try:
            reply = self._tts.request(request, timeout=self._timeout)
        except TimeoutError:
            logger.error("No speech within %s seconds, skipping: %r", self._timeout, request.text)
            return None
        if isinstance(reply, SICFailureMessage):
            logger.error("Speech request failed, skipping: %r. %s", request.text, reply.message)
            return None
        if reply is None or not reply.waveform:
            logger.error("Speech request returned no audio, skipping: %r", request.text)
            return None
        return reply

    def _say_chunk(self, tts_key: str, request, speech: _Speech, amplified: bool, always_regenerate: bool) -> bool:
        """Play one piece of text, from the cache if possible. Return False when the rest must not be spoken."""
        if speech.stop.is_set():
            return False
        cached_path = None if always_regenerate else self._tts_cacher.load_audio_file(tts_key)
        if cached_path:
            audio, sample_rate = _read_wav_bytes(cached_path)
        else:
            reply = self._request_speech(request)
            if reply is None:
                return False
            audio, sample_rate = reply.waveform, reply.sample_rate
            # Before amplifying, and also after a cancel: the sentence is usually repeated after a pause.
            self._tts_cacher.save_audio_file(tts_key, audio, sample_rate)
        return self._play(speech, _amplify_audio(audio) if amplified else audio, sample_rate)
