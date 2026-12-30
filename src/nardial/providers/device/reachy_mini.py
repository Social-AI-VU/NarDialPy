import asyncio
import random as rand
from typing import Any

from nardial.providers.device import AnimationStyle
from nardial.providers.device.sic_audio import SICAudioStreaming

from sic_framework.devices.reachy_mini import ReachyMiniDevice


# _SPEAKING_ACTS =
# _SPEAKING_EXPRESSIONS =


class ReachyMiniAdapter(SICAudioStreaming):
    def __init__(self, device: ReachyMiniDevice):
        super().__init__()
        self._device = device

    def setup(self, logger: Any) -> None:
        self._setup_speaker(self._device.speakers, logger)
        self._logger.info("Device is REACHYMINI")

    def get_mic(self) -> Any | None:
        return self._device.mic

    def say_natively(self, text: str, language: str = "en", animated: bool = False) -> None:
        pass

    def play_animation(self, animation_name: str, run_async: bool = False) -> None:
        pass

    def play_speaking_animation(self, style: AnimationStyle) -> None:
        pass

    def play_motion_sequence(self, file_path: str) -> None:
        pass

    def set_leds(self, r: float = 0, g: float = 0, b: float = 0, name: str = "FaceLeds") -> None:
        pass

    def signal_listening(self, start: bool = True) -> None:
        pass

    def disconnect(self) -> None:
        self._device.stop_device()
