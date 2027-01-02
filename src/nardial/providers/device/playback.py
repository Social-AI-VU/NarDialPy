import logging
from threading import Event, Lock, Thread
from typing import Callable, Iterable

from nardial.providers.device import DeviceAdapter

logger = logging.getLogger(__name__)


class Playback:
    """Plays one sound, or several pieces of audio that belong together, so that another thread can stop it.

    Do not start another playback on the same device before ``play()`` or ``play_stream()`` has returned: a stop is
    for all audio of the device.
    """

    # A stop can overtake the audio on its way to the device, so cancel() repeats it until the audio has stopped.
    STOP_INTERVAL = 0.1
    STOP_TIMEOUT = 2.0

    def __init__(self, device: DeviceAdapter):
        self._device = device
        self._cancelled = Event()
        self._lock = Lock()  # protects _is_playing, and keeps a late stop away from the next audio
        self._is_playing = False
        self._played = Event()  # set when the piece of audio that is playing has returned

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @staticmethod
    def can_stop(device: DeviceAdapter) -> bool:
        """Whether the device can stop audio that is playing."""
        return getattr(device, "supports_audio_streaming", False) is True

    def play(self, audio: bytes, sample_rate: int) -> bool:
        """Play audio and wait until it has ended. Does nothing after ``cancel()``. Return False when cancelled."""
        return self._play(self._device.play_audio_bytes, audio, sample_rate)

    def play_stream(self, chunks: Iterable[bytes], sample_rate: int) -> bool:
        """Like ``play()``, for 16-bit mono audio that is still arriving. Only for a device that ``can_stop()``.

        After ``cancel()`` this returns at the next chunk, so the caller must then end ``chunks``.
        """
        return self._play(self._device.play_audio_stream, chunks, sample_rate)

    def _play(self, play_on_device: Callable, audio, sample_rate: int) -> bool:
        with self._lock:
            if self.cancelled:
                return False
            self._played.clear()
            self._is_playing = True
        try:
            play_on_device(audio, sample_rate)
        finally:
            with self._lock:
                self._is_playing = False
                self._played.set()
        return not self.cancelled

    def cancel(self) -> None:
        """Nothing new starts, and audio that is playing stops. Does not wait.

        On a device that cannot stop audio, the piece of audio that is playing finishes.
        """
        if self.cancelled:
            return
        self._cancelled.set()
        if self.can_stop(self._device) and self._stop_device():
            Thread(target=self._repeat_stop, name="audio-stop", daemon=True).start()

    def _stop_device(self) -> bool:
        """Stop the device if it plays this audio. Return False when it does not."""
        with self._lock:
            if self._is_playing:
                self._device.stop_audio()
            return self._is_playing

    def _repeat_stop(self) -> None:
        for _ in range(round(self.STOP_TIMEOUT / self.STOP_INTERVAL)):
            if self._played.wait(self.STOP_INTERVAL) or not self._stop_device():
                return
        logger.warning("The device did not stop the audio within %s seconds", self.STOP_TIMEOUT)
