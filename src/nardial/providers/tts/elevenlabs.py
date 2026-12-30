import re

from sic_framework.services.elevenlabs_tts.elevenlabs_tts import (
    ElevenLabsTTS,
    ElevenLabsTTSConf,
    GetElevenLabsSpeechRequest,
)

from nardial.providers.device import DeviceAdapter
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.tts.sic_tts import SICTTSProvider


class ElevenLabsTTSProvider(SICTTSProvider):
    """TTS provider backed by the SIC ElevenLabs service with optional audio caching."""

    def __init__(self, conf: ElevenLabsTTSConf, device: DeviceAdapter,
                 tts_cacher: TTSCacher = None, timeout: float = 10.0):
        super().__init__(device, tts_cacher, timeout)
        self._conf = conf
        self._tts = ElevenLabsTTS(conf=conf)

    @staticmethod
    def _validate_and_normalize_voice_settings(voice_settings):
        if voice_settings is None:
            return {}
        if not isinstance(voice_settings, dict):
            raise ValueError("ElevenLabs voice_settings must be an object")
        allowed = {"voice_id", "speaking_rate", "model_id", "language"}
        unknown = set(voice_settings.keys()) - allowed
        if unknown:
            raise ValueError(f"Unsupported ElevenLabs voice_settings fields: {sorted(unknown)}")
        if "voice_id" in voice_settings and not isinstance(voice_settings["voice_id"], str):
            raise ValueError("ElevenLabs voice_settings.voice_id must be string")
        if "model_id" in voice_settings and not isinstance(voice_settings["model_id"], str):
            raise ValueError("ElevenLabs voice_settings.model_id must be string")
        if "speaking_rate" in voice_settings and not isinstance(voice_settings["speaking_rate"], (int, float)):
            raise ValueError("ElevenLabs voice_settings.speaking_rate must be numeric")
        if "language" in voice_settings and not isinstance(voice_settings["language"], str):
            raise ValueError("ElevenLabs voice_settings.language must be string")
        return voice_settings

    def speak(self, text: str, amplified: bool = False, always_regenerate: bool = False,
              chunk_audio: bool = True, voice_settings=None, **kwargs) -> None:
        voice_settings = self._validate_and_normalize_voice_settings(voice_settings)
        voice_id = voice_settings.get("voice_id", self._conf.voice_id)
        speaking_rate = voice_settings.get("speaking_rate", self._conf.speaking_rate)
        model_id = voice_settings.get("model_id", self._conf.model_id)
        chunks = [text] if (not chunk_audio or model_id == 'eleven_v3') else self._split_text(text)

        with self._speaking() as speech:
            for chunk in chunks:
                tts_key = self._tts_cacher.make_tts_key({
                    "key_version": self.CACHE_KEY_VERSION,
                    "text": self._tts_cacher.normalize_text(chunk),
                    "tts_service": "ELEVENLABS",
                    "speaking_rate": speaking_rate,
                    "stability": self._conf.stability,
                    "voice_id": voice_id,
                    "model_id": model_id,
                })
                # 'language' is not accepted by GetElevenLabsSpeechRequest; omit it
                request = GetElevenLabsSpeechRequest(
                    text=chunk, voice_id=voice_id, speaking_rate=speaking_rate, model_id=model_id)
                if not self._say_chunk(tts_key, request, speech, amplified, always_regenerate):
                    return

    def close(self) -> None:
        self._tts.stop_component()

    @staticmethod
    def _split_text(text: str, max_len: int = 80, min_tail: int = 20) -> list[str]:
        text = text.strip()
        if len(text) <= max_len:
            return [text]
        chunks = []
        for sentence in re.split(r'(?<=[,.?!])(?=\s|[A-Z])', text):
            sentence = sentence.strip()
            if not sentence:
                continue
            while len(sentence) > max_len:
                chunk = sentence[:max_len]
                # Not at a comma: one without a space after it can be part of a number, such as 3,5
                break_pos = chunk.rfind(' ')
                if break_pos == -1 or break_pos < max_len // 3:
                    break_pos = max_len
                if len(sentence) - break_pos < min_tail:
                    break_pos = len(sentence)
                chunks.append(sentence[:break_pos].strip())
                sentence = sentence[break_pos:].strip()
            if sentence:
                chunks.append(sentence)
        return chunks
