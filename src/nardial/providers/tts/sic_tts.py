import logging
from contextlib import contextmanager
from threading import Lock

from sic_framework.core.message_python2 import SICFailureMessage

from nardial.providers.device import DeviceAdapter
from nardial.providers.device.playback import Playback
from nardial.providers.tts import TTSProvider, _amplify_audio, _read_wav_bytes
from nardial.providers.tts.cacher import TTSCacher

logger = logging.getLogger(__name__)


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

    def __init__(self, device: DeviceAdapter, tts_cacher: TTSCacher = None, timeout: float = 10.0):
        self._device = device
        self._tts_cacher = tts_cacher or TTSCacher()
        self._timeout = timeout
        self._speak_lock = Lock()
        self._speech = Playback(device)

    def cancel(self) -> None:
        """Stop the latest ``speak`` call: nothing new starts, and audio that is playing stops.

        On a device without ``supports_audio_streaming``, the piece of audio that is playing finishes.
        """
        self._speech.cancel()

    @contextmanager
    def _speaking(self):
        """Wait until the previous ``speak`` call has ended, and give this one its own stop flag."""
        # Set before waiting for the lock, so that cancel() also reaches a call that is still waiting.
        speech = self._speech = Playback(self._device)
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

    def _say_chunk(self, tts_key: str, request, speech: Playback, amplified: bool, always_regenerate: bool) -> bool:
        """Play one piece of text, from the cache if possible. Return False when the rest must not be spoken."""
        if speech.cancelled:
            return False
        cached_path = None if always_regenerate else self._tts_cacher.load_audio_file(tts_key)
        if cached_path:
            return self._play(*_read_wav_bytes(cached_path), speech, amplified)
        return self._say_new(tts_key, request, speech, amplified)

    def _say_new(self, tts_key: str, request, speech: Playback, amplified: bool) -> bool:
        """Request, save and play audio that is not in the cache. Return False when the rest must not be spoken."""
        reply = self._request_speech(request)
        if reply is None:
            return False
        # Before amplifying, and also after a cancel: the sentence is usually repeated after a pause.
        self._tts_cacher.save_audio_file(tts_key, reply.waveform, reply.sample_rate)
        return self._play(reply.waveform, reply.sample_rate, speech, amplified)

    @staticmethod
    def _play(audio: bytes, sample_rate: int, speech: Playback, amplified: bool) -> bool:
        return speech.play(_amplify_audio(audio) if amplified else audio, sample_rate)
