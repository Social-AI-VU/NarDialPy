import contextvars
import uuid
from threading import Event, Lock
from typing import Any, Iterable

from sic_framework.core.message_python2 import (
    AudioChunkMessage,
    AudioPlaybackMessage,
    AudioRequest,
    StopAudioMessage,
)
from sic_framework.devices.desktop import Desktop

from nardial.providers.device import AnimationStyle
from nardial.turn_log import audio_started


class _Stream:
    """An audio stream that is being played."""

    def __init__(self):
        self.id = str(uuid.uuid4())  # the speakers ignore an ID that was used before
        self.ended = Event()  # it was played or stopped
        # The speakers report the start on another thread, which does not know the current speech of the turn log.
        self.context = contextvars.copy_context()


class DesktopAdapter:
    supports_audio_streaming = True

    # How much longer than its audio a stream may take, before we stop waiting for the speakers.
    STREAM_END_MARGIN = 10.0

    def __init__(self, device: Desktop):
        self._device = device
        self._speaker = None
        self._logger = None
        self._streams = {}
        self._streams_lock = Lock()

    def setup(self, logger: Any) -> None:
        self._speaker = self._device.speakers
        self._speaker.register_callback(self._on_playback)
        self._logger = logger
        self._logger.info("Device is COMPUTER")

    def get_mic(self) -> Any | None:
        return self._device.mic

    def play_audio_bytes(self, audio_bytes: bytes, sample_rate: int) -> None:
        audio_started()
        self._speaker.request(AudioRequest(audio_bytes, sample_rate))

    def play_audio_stream(self, chunks: Iterable[bytes], sample_rate: int) -> None:
        """Play 16-bit mono audio while it is still arriving. Returns when the sound has ended or was stopped.

        After a stop it returns at the next chunk, so ``chunks`` must not wait forever.
        """
        stream = _Stream()
        with self._streams_lock:
            self._streams[stream.id] = stream
        try:
            seconds = 0.0
            for chunk in chunks:
                if not self._send_chunk(stream, chunk, sample_rate):
                    return
                seconds += len(chunk) / (2 * sample_rate)
            if not self._send_chunk(stream, b"", sample_rate, is_last=True):
                return
            if not stream.ended.wait(seconds + self.STREAM_END_MARGIN):
                self._logger.warning("The speakers did not report the end of an audio stream, stopping it")
        finally:
            with self._streams_lock:
                del self._streams[stream.id]
            if not stream.ended.is_set():  # an error, or no report from the speakers
                self._speaker.send_message(StopAudioMessage(stream.id))

    def _send_chunk(self, stream: _Stream, chunk: bytes, sample_rate: int, is_last: bool = False) -> bool:
        """Send a chunk, or return False when the stream has ended."""
        with self._streams_lock:  # a stop comes before or after this chunk, and never in between
            if stream.ended.is_set():
                return False
            self._speaker.send_message(AudioChunkMessage(chunk, sample_rate, stream.id, is_last=is_last))
            return True

    def stop_audio(self) -> None:
        """Stop all audio on the speakers, including that of ``play_audio_bytes``. Does not wait."""
        with self._streams_lock:
            for stream in self._streams.values():
                stream.ended.set()
            self._speaker.send_message(StopAudioMessage())

    def _on_playback(self, message: AudioPlaybackMessage) -> None:
        with self._streams_lock:
            stream = self._streams.get(message.stream_id)
        if stream is None:
            return
        if message.state == AudioPlaybackMessage.STARTED:
            stream.context.run(audio_started)
        else:
            stream.ended.set()

    def say_natively(self, text: str, language: str = "en", animated: bool = False) -> None:
        pass

    def play_animation(self, animation_name: str, run_async: bool = False) -> None:
        print(f"[Desktop] Animation: {animation_name}")

    def play_speaking_animation(self, style: AnimationStyle) -> None:
        pass

    def play_motion_sequence(self, file_path: str) -> None:
        pass

    def set_leds(self, r: float = 0, g: float = 0, b: float = 0, name: str = "FaceLeds") -> None:
        pass

    def signal_listening(self, start: bool = True) -> None:
        pass

    def disconnect(self) -> None:
        pass
