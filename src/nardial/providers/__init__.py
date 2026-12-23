from sic_framework.core import sic_logging

from nardial.providers.device import DeviceAdapter, AnimationStyle
from nardial.providers.tts import TTSProvider
from nardial.providers.nlu import NLUProvider, NLUResult
from nardial.providers.llm import LLMProvider, Message
from nardial.providers.vector_store import VectorStoreProvider
from nardial.providers.screen import ScreenProvider

__all__ = [
    "DeviceAdapter", "AnimationStyle",
    "TTSProvider",
    "NLUProvider", "NLUResult",
    "LLMProvider", "Message",
    "VectorStoreProvider",
    "ScreenProvider",
]

# SIC logs at DEBUG level by default. Devices and providers connect to SIC before the agent applies
# InteractionConfig(log_level=...), so without this the terminal fills with DEBUG messages at startup.
sic_logging.set_log_level(sic_logging.INFO)
