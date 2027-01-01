import asyncio
import functools
import json
import logging
import queue
import wave
from os.path import exists
from pathlib import Path
from threading import Thread
from time import strftime

from sic_framework.core import sic_logging
from sic_framework.core.sic_application import SICApplication

from nardial.controls import SessionControl
from nardial.events import EventBus
from nardial.listen_settings import LISTEN_SETTING_FIELDS, ListenSettings, resolve_listen_settings
from nardial.log import set_log_level
from nardial.private_folder import keep_out_of_git
from nardial.providers.nlu.keywords import match_keywords, yesno_keywords
from nardial.providers.device import DeviceAdapter, AnimationStyle
from nardial.providers.device.playback import Playback
from nardial.providers.tts import TTSProvider, _amplify_audio
from nardial.providers.nlu import NLUProvider, NLUResult
from nardial.providers.llm import LLMProvider, Message
from nardial.providers.vector_store import VectorStoreProvider
from nardial.providers.screen import ScreenProvider
from nardial.providers.vad import VADProvider
from nardial.turn_log import (
    END_CANCELLED, END_ERROR, END_KEYWORD, END_PAUSE, END_SILENCE, END_SKIP, ListenTiming, SpeechTiming,
)

logger = logging.getLogger(__name__)


class InteractionConfig:
    """
    Configuration class for managing behavioral parameters of the interaction orchestrator.
    Service-specific configuration (TTS, NLU, LLM, vector store) is handled by the respective providers.
    """

    def __init__(self, language="en", post_speech_delay=None,
                 signal_listening_behavior=True, listen_timeout=10, controls=None,
                 keyword_shortcut=None, listen_settings=None, yesno_keywords=None,
                 vad_endpointing=None, vad_silence_delay=None, log_level=sic_logging.INFO,
                 log_to_file=True, llm_failure_text=None, llm_followup_fallback=None,
                 llm_turn_fallback=None):
        """
        :param language: Language of the interaction ("en", "nl"); selects the default yes/no synonyms.
        :param controls: Optional pause/skip controls, e.g.
            `{"start_paused": True, "toggle_pause": ["space"], "skip_listen": ["s"]}`.
            See `nardial.controls.SessionControl`.
        :param keyword_shortcut: Agent-wide switch for the keyword shortcut: stop listening as soon as a
            short expected answer (a yes/no synonym or an ask_options option) is recognised. On by default.
        :param listen_settings: Per recognition type overrides of the listen settings, e.g.
            `{"ask_options": {"keyword_shortcut": False}}`. Moves can override them again.
            See `nardial.listen_settings`.
        :param yesno_keywords: Replaces the default synonym list of each intent it names, e.g.
            `{INTENT_YESNO_NO: YESNO_KEYWORDS["nl"][INTENT_YESNO_NO] + ["heb ik niet"]}`.
            See `nardial.providers.nlu.keywords`.
        :param vad_endpointing: Agent-wide switch: stop listening after the user has spoken and then been
            silent for `vad_silence_delay` seconds, as detected by the agent's `vad_provider`. Off by default.
        :param vad_silence_delay: Seconds of silence after speech before listening stops (default 0.5).
        :param log_level: Lowest level of NarDialPy and SIC log messages to show in the terminal, and of SIC log
            messages to write to SIC's log file, e.g. ``sic_logging.DEBUG`` (default INFO). Applied when the agent is created; before that,
            the level is INFO.
        :param log_to_file: Write SIC's log, which includes the transcripts of what was heard, to
            ``./logs`` (default True). Applied when the agent is created.
        :param llm_failure_text: What the robot says when an LLM dialog ends because the LLM fails, e.g.
            "Let's do something else." A text, or a list of texts to choose from, which can contain
            ``%variable%`` placeholders. By default it says nothing. A move or LLM dialog in the dialog
            JSON can have its own ``llm_failure_text``; the same holds for the two settings below.
        :param llm_followup_fallback: What the robot says when the LLM gives no follow-up sentence
            (``llm_followup``), e.g. ["Thanks for telling me!", "Good to know!"].
        :param llm_turn_fallback: What the robot says when the LLM gives no answer during an LLM dialog,
            e.g. ["Can you tell me more?", "How come?"]. The robot listens after it.
        """
        self.language = language
        self.post_speech_delay = post_speech_delay
        self.signal_listening_behavior = signal_listening_behavior
         # Default seconds to listen for a user answer; moves can override it with their own "timeout".
        self.listen_timeout = listen_timeout
        self.controls = controls
        self.keyword_shortcut = keyword_shortcut
        self.listen_settings = listen_settings or {}
        self.yesno_keywords = yesno_keywords
        self.vad_endpointing = vad_endpointing
        self.vad_silence_delay = vad_silence_delay
        self.log_level = log_level
        self.log_to_file = log_to_file
        self.llm_failure_text = llm_failure_text
        self.llm_followup_fallback = llm_followup_fallback
        self.llm_turn_fallback = llm_turn_fallback
        self.animated = True
        self.animation_style = AnimationStyle.EXPLANATORY
        self.always_regenerate = False
        self.chunk_audio = True

    def resolve_listen_settings(self, listen_type=None, move_settings=None) -> ListenSettings:
        """Listen settings for one listen: the move's settings, then the recognition type's, then the agent's."""
        agent = {name: getattr(self, name, None) for name in LISTEN_SETTING_FIELDS}
        return resolve_listen_settings(agent, self.listen_settings, listen_type, move_settings)

    def get_yesno_keywords(self) -> dict[str, list[str]]:
        """Yes/no/don't know synonyms for ``language``, with ``yesno_keywords`` applied."""
        return yesno_keywords(self.language, self.yesno_keywords)

    @staticmethod
    def apply_config_defaults(config_attr, param_names):
        """
        Decorator factory that injects default values from a configuration object
        into function arguments when they are not explicitly provided.
        """
        def decorator(func):
            @functools.wraps(func)
            async def wrapper(self, *args, **kwargs):
                config = getattr(self, config_attr)
                for name in param_names:
                    if kwargs.get(name) is None:
                        kwargs[name] = getattr(config, name)
                return await func(self, *args, **kwargs)
            return wrapper
        return decorator


class InteractionOrchestrator:
    # Seconds a stopped listen may take to return its result, used when the NLU provider sets no stop_grace_seconds.
    DEFAULT_STOP_GRACE_SECONDS = 3.0

    # Called with an event (dict) after each listen and each time the robot spoke, with their times; see
    # nardial.turn_log. SessionManager sets it to add them to the session log.
    on_turn_event = None

    def __init__(self, device: DeviceAdapter, tts_provider: TTSProvider,
                 nlu_provider: NLUProvider, llm_provider: LLMProvider | None = None,
                 vector_store: VectorStoreProvider | None = None,
                 screen_provider: ScreenProvider | None = None,
                 int_config: InteractionConfig = None,
                 vad_provider: VADProvider | None = None):

        if int_config is None:
            int_config = InteractionConfig()

        # Development Logging
        self.app = SICApplication()
        self.logger = self.app.get_app_logger()
        self.app.set_log_level(int_config.log_level)
        set_log_level(int_config.log_level)
        if int_config.log_to_file:
            self.app.set_log_file_path("./logs")
            keep_out_of_git("./logs")

        self.logger.info("SETTING UP BASIC PROCESSING")

        # Data logging
        self._log_queue = None
        self._log_thread = None

        # Interaction configuration
        self.interaction_conf = int_config

        self.logger.info("SETTING UP LLM")
        self.llm_provider = llm_provider
        self.logger.info('Complete')

        self.logger.info("SETTING UP VECTOR STORE")
        self.vector_store = vector_store
        self.logger.info('Complete')

        self.logger.info("SETTING UP SCREEN PROVIDER")
        self.screen_provider = screen_provider
        self.logger.info('Complete')

        self.logger.info("SETTING UP TTS")
        self.tts_provider = tts_provider
        self.logger.info('Complete')

        self.logger.info("SETTING UP DEVICE")
        self.device = device
        device.setup(self.logger)
        self.logger.info("Complete")

        self.logger.info("SETTING UP NLU")
        self.nlu_provider = nlu_provider
        # Optional voice activity detection for vad_endpointing.
        self.vad_provider = vad_provider
        self.logger.info("Complete and ready for interaction!")

        # Pause/skip controls from InteractionConfig.controls; started by start_controls().
        self.control = SessionControl(int_config.controls) if int_config.controls else None

    def start_logging(self, log_id, init_data: dict):
        folder = Path("logs")
        folder.mkdir(parents=True, exist_ok=True)
        keep_out_of_git(folder)
        log_path = folder / f"{log_id}.log"
        self._log_queue = queue.Queue()
        self._log_thread = Thread(target=self.log_writer, args=(log_path,), daemon=True)
        self._log_thread.start()

        timestamp = strftime("%Y-%m-%d %H:%M:%S")
        self._log_queue.put(f'[{timestamp}] ### START NEW LOG ###')
        self._log_queue.put(', '.join(f"{k}: {v}" for k, v in init_data.items()))

    def stop_logging(self):
        if self._log_queue:
            self._log_queue.put(None)
        if self._log_thread:
            self._log_thread.join()

    def log_writer(self, log_path):
        with open(log_path, 'a', encoding='utf-8') as f:
            while True:
                item = self._log_queue.get()
                if item is None:
                    break  # Exit signal
                f.write(item + '\n')
                f.flush()

    def log_utterance(self, speaker, text):
        if self._log_queue:
            timestamp = strftime("%Y-%m-%d %H:%M:%S")
            self._log_queue.put(f"[{timestamp}] {speaker}: {text}")

    def log_recognition_result(self, recognition_result):
        if self._log_queue:
            timestamp = strftime("%Y-%m-%d %H:%M:%S")
            self._log_queue.put(f"[{timestamp}] recognition result: {recognition_result}")

    async def _push_transcript(self, text: str) -> None:
        """Push the robot's spoken text to the screen's conversation log.

        Called by :meth:`say` after every TTS call.  Both bundled implementations
        (``NullScreenProvider``, ``SICScreenAdapter``) are non-blocking — the
        ``await`` returns immediately.
        """
        if self.screen_provider is not None:
            await self.screen_provider.show_transcript(text)

    async def _push_user_transcript(self, text: str) -> None:
        """Push the user's recognised speech to the screen's conversation log.

        Called by :meth:`listen` when a non-empty transcript is returned by the
        NLU provider.  Lets the screen show both sides of the conversation.
        """
        if self.screen_provider is not None:
            await self.screen_provider.show_user_transcript(text)

    @InteractionConfig.apply_config_defaults('interaction_conf', ['post_speech_delay', 'animated', 'always_regenerate', 'chunk_audio'])
    async def say(self, text, post_speech_delay=None, animated=False, amplified=False, always_regenerate=False, chunk_audio=False,
            voice_settings=None):
        speak = functools.partial(self._say, text, post_speech_delay=post_speech_delay, animated=animated,
                                  amplified=amplified, always_regenerate=always_regenerate,
                                  chunk_audio=chunk_audio, voice_settings=voice_settings)
        control = await self._active_control()
        if control is None:
            return await speak()
        # A pause stops the sentence; it is spoken again from the start after resume.
        return await control.run(speak)

    async def _say(self, text, post_speech_delay, animated, amplified, always_regenerate, chunk_audio,
                   voice_settings):
        if animated:
            self.device.play_speaking_animation(self.interaction_conf.animation_style)
        speech = SpeechTiming()
        finished = False
        try:
            with speech:
                await asyncio.to_thread(
                    self.tts_provider.speak, text,
                    amplified=amplified,
                    always_regenerate=always_regenerate,
                    chunk_audio=chunk_audio,
                    voice_settings=voice_settings,
                )
            finished = True
        except asyncio.CancelledError:
            self.tts_provider.cancel()
            raise
        finally:
            self._emit_turn_event(speech.event(interrupted=not finished))
        self.log_utterance(speaker='robot', text=text)
        await self._push_transcript(text)
        if post_speech_delay and post_speech_delay > 0:
            await asyncio.sleep(post_speech_delay)

    def _emit_turn_event(self, event: dict) -> None:
        if self.on_turn_event is not None:
            self.on_turn_event(event)

    async def listen(self, context=None, timeout=None, listen_type=None, keywords=None,
                     listen_settings=None) -> NLUResult:
        """Listen for one user answer.

        :param listen_type: Recognition type ("ask_yesno", "ask_options", ...) whose
            ``InteractionConfig.listen_settings`` apply.
        :param keywords: Expected answers as ``{label: [phrases]}``. With the keyword shortcut on and a
            provider that streams interim transcripts, listening stops as soon as a short interim
            transcript matches, and the result's ``intent`` is the matched label.
        :param listen_settings: The move's own listen settings, which override all others.
        """
        if timeout is None:
            timeout = self.interaction_conf.listen_timeout
        settings = self.interaction_conf.resolve_listen_settings(listen_type, listen_settings)
        if not (settings.keyword_shortcut and keywords
                and getattr(self.nlu_provider, "supports_interim_results", False)):
            keywords = None

        timing = ListenTiming(listen_type)
        hear = functools.partial(self._listen, context=context, timeout=timeout,
                                 keywords=keywords, settings=settings, timing=timing)
        control = await self._active_control()
        if control is None:
            return await hear()
        # A pause or skip_listen stops listening (Dialogflow sends StopListeningMessage), so the
        # audio heard so far is still recognised. After a pause the dialog continues after the listen.
        stopped = False

        def stop():
            nonlocal stopped
            stopped = True
            timing.stop(END_PAUSE if control.paused else END_SKIP)
            self.nlu_provider.cancel()

        # How long to wait for the result after stopping; providers that transcribe after
        # recording (Whisper) need longer than the default.
        stop_grace_seconds = getattr(self.nlu_provider, "stop_grace_seconds", self.DEFAULT_STOP_GRACE_SECONDS)
        result = await control.run(hear, on_stop=stop, stop_grace_seconds=stop_grace_seconds)
        if result is None:
            result = NLUResult(transcript="")
        result.interrupted = stopped
        return result

    async def _listen(self, context, timeout, keywords=None, settings=None, timing=None) -> NLUResult:
        timing = timing or ListenTiming()
        await self._finish_previous_listen()
        if self.interaction_conf.signal_listening_behavior:
            self.device.signal_listening(start=True)
        has_transcripts = getattr(self.nlu_provider, "supports_interim_results", False)
        stop_vad, vad_on_interim = self._start_vad_endpointing(settings, timing, require_transcript=has_transcripts)

        def on_interim(transcript, is_final):
            # Called from the provider's thread.
            timing.transcript(transcript)
            if vad_on_interim is not None:
                vad_on_interim(transcript, is_final)

        result = None
        timing.start()
        try:
            if keywords:
                result = await self._listen_with_keyword_shortcut(context, timeout, keywords, settings,
                                                                  timing, on_interim)
            elif has_transcripts:
                result = await asyncio.to_thread(
                    self.nlu_provider.listen, context=context, timeout=timeout, on_interim=on_interim
                )
            else:
                result = await asyncio.to_thread(
                    self.nlu_provider.listen, context=context, timeout=timeout
                )
        except asyncio.CancelledError:
            timing.stop(END_CANCELLED)
            self.nlu_provider.cancel()
            raise
        except Exception:
            timing.stop(END_ERROR)
            raise
        finally:
            turn_event = timing.event(result, timeout)
            if stop_vad is not None:
                stop_vad()
            if self.interaction_conf.signal_listening_behavior:
                self.device.signal_listening(start=False)
            self._emit_turn_event(turn_event)
        if result.transcript:
            self.log_utterance(speaker='user', text=result.transcript)
            await self._push_user_transcript(result.transcript)
        return result

    async def _listen_with_keyword_shortcut(self, context, timeout, keywords, settings, timing,
                                            also_on_interim=None) -> NLUResult:
        """Listen, but return as soon as an interim transcript matches one of ``keywords``.

        A match must stay unchanged for ``settings.keyword_confirm_delay`` seconds (a final
        transcript is accepted at once). Listening is then stopped and the matched label is
        returned as the intent right away; the provider's own late result is discarded by
        :meth:`_finish_previous_listen` at the start of the next listen. ``also_on_interim`` is
        passed every interim transcript as well (used by VAD endpointing and the turn-taking log).
        """
        loop = asyncio.get_running_loop()
        matched = loop.create_future()
        confirm = None
        confirming = None  # transcript whose match is being confirmed

        def accept(result):
            if not matched.done():
                timing.stop(END_KEYWORD)
                matched.set_result(result)

        def on_interim_in_loop(transcript, is_final):
            nonlocal confirm, confirming
            if matched.done():
                return
            if confirm is not None:
                if transcript == confirming and not is_final:
                    return  # Dialogflow repeats unchanged transcripts; keep the running confirmation
                confirm.cancel()  # the transcript changed, so an earlier match is not confirmed
                confirm = confirming = None
            label = match_keywords(transcript, keywords, settings.keyword_max_words)
            if label is None:
                return
            result = NLUResult(transcript=transcript, intent=label)
            if is_final or settings.keyword_confirm_delay <= 0:
                accept(result)
            else:
                confirm = loop.call_later(settings.keyword_confirm_delay, accept, result)
                confirming = transcript

        def on_interim(transcript, is_final):
            # Called from the provider's thread, possibly after the event loop has closed.
            if also_on_interim is not None:
                also_on_interim(transcript, is_final)
            try:
                loop.call_soon_threadsafe(on_interim_in_loop, transcript, is_final)
            except RuntimeError:
                pass

        listening = asyncio.ensure_future(asyncio.to_thread(
            self.nlu_provider.listen, context=context, timeout=timeout, on_interim=on_interim
        ))
        try:
            await asyncio.wait({listening, matched}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            self._previous_listen = listening
            raise
        finally:
            if confirm is not None:
                confirm.cancel()
        if listening.done():
            return listening.result()
        logger.info(f"Keyword shortcut: '{matched.result().transcript}' -> {matched.result().intent}")
        self.nlu_provider.cancel()
        self._previous_listen = listening
        return matched.result()

    def _start_vad_endpointing(self, settings, timing, require_transcript=False):
        """Stop listening once the user has spoken and then been silent for ``settings.vad_silence_delay``.

        Returns ``(stop, on_interim)``: a function that ends the watch, and a callback for the NLU
        provider's interim transcripts; both are None when ``vad_endpointing`` is off or there is no
        ``vad_provider``. Silence before the user has spoken never stops listening.

        With ``require_transcript`` (an NLU provider with interim transcripts), the user counts as
        having spoken only once a non-empty transcript arrives. The VAD alone also reacts to the
        robot's own voice and to noise, which would end the listen before the user said anything.
        If the VAD reported speech and then silence during this listen before the first transcript
        arrived (a short answer), the silence wait starts when the transcript arrives. Without ``require_transcript``, a VAD report of speech counts
        too. The transcript also matters when the user answers right after the robot: the VAD then
        still reports the robot's speech and never reports a new start of speech.

        ``timing`` (a ``ListenTiming``) gets every change the VAD reports.
        """
        vad = getattr(self, "vad_provider", None)
        if vad is None or settings is None or not settings.vad_endpointing:
            return None, None
        loop = asyncio.get_running_loop()
        active = True
        heard_speech = False
        vad_speaking = None  # last state the VAD reported during this listen
        vad_heard_speech = False  # the VAD reported speech during this listen
        silence = None

        def stop_listening():
            logger.info(f"VAD: {settings.vad_silence_delay} s of silence after speech, stop listening")
            timing.stop(END_SILENCE)
            self.nlu_provider.cancel()

        def on_change_in_loop(is_speaking):
            nonlocal heard_speech, vad_speaking, vad_heard_speech, silence
            if not active:
                return  # queued before the listen ended
            vad_speaking = is_speaking
            vad_heard_speech = vad_heard_speech or is_speaking
            if silence is not None:
                silence.cancel()
                silence = None
            if is_speaking:
                if not require_transcript:
                    heard_speech = True
            elif heard_speech:
                silence = loop.call_later(settings.vad_silence_delay, stop_listening)

        def on_change(is_speaking):
            # Called from the provider's thread, possibly after the event loop has closed.
            timing.vad(is_speaking)
            try:
                loop.call_soon_threadsafe(on_change_in_loop, is_speaking)
            except RuntimeError:
                pass

        def on_transcript_in_loop(transcript):
            nonlocal heard_speech, silence
            if not active or not transcript.strip() or heard_speech:
                return
            heard_speech = True
            if vad_heard_speech and vad_speaking is False and silence is None:
                # The VAD reported a short answer and the silence after it before its transcript arrived.
                silence = loop.call_later(settings.vad_silence_delay, stop_listening)

        def on_interim(transcript, is_final):
            # Called from the NLU provider's thread.
            try:
                loop.call_soon_threadsafe(on_transcript_in_loop, transcript)
            except RuntimeError:
                pass

        def stop():
            nonlocal active
            active = False
            vad.stop()
            if silence is not None:
                silence.cancel()

        vad.start(on_change)
        return stop, on_interim

    async def _finish_previous_listen(self):
        """Wait for a listen stopped by the keyword shortcut, so its late result is not used as the next answer."""
        previous = getattr(self, "_previous_listen", None)
        self._previous_listen = None
        if previous is None:
            return
        stop_grace_seconds = getattr(self.nlu_provider, "stop_grace_seconds", self.DEFAULT_STOP_GRACE_SECONDS)
        await asyncio.wait({previous}, timeout=stop_grace_seconds)
        if not previous.done():
            self.logger.warning("Previous listen did not finish in time; listening again anyway")
        elif not previous.cancelled():
            previous.exception()  # the result is discarded; retrieve any error so asyncio does not warn

    async def request_from_llm(self, user_prompt=None, context_messages=None, system_prompt=None,
                         json_response=False, rag_enabled: bool = False, index_name: str | None = None,
                         rag_query: str | None = None):
        if self.llm_provider is None:
            self.logger.warning("No LLM provider configured")
            return None

        if rag_query is None:
            rag_query = user_prompt
        if rag_enabled and self.vector_store is not None and rag_query is not None and str(rag_query).strip():
            try:
                snippets = self.vector_store.query(str(rag_query).strip(), index_name=index_name)
            except Exception as e:
                self.logger.error(f"Looking up knowledge for the LLM failed: {type(e).__name__}: {e}")
                return None
            if snippets:
                rag_prefix = (
                    "Use the following retrieved knowledge as supporting context. "
                    "If it conflicts with conversation context, note uncertainty instead of inventing facts.\n\n"
                    + "\n\n".join(snippets)
                )
                system_prompt = f"{system_prompt}\n\n{rag_prefix}" if system_prompt else rag_prefix

        messages: list[Message] = []
        if context_messages:
            for msg in context_messages:
                if isinstance(msg, Message):
                    messages.append(msg)
                elif isinstance(msg, dict):
                    messages.append(Message(role=msg.get("role", "user"), content=msg.get("content", "")))
                elif isinstance(msg, str):
                    messages.append(Message(role="user", content=msg))
        if user_prompt is not None:
            messages.append(Message(role="user", content=str(user_prompt)))

        try:
            text = await asyncio.to_thread(
                self.llm_provider.complete, messages, system_prompt=system_prompt or ""
            )
            if json_response:
                return json.loads(text)
            return text
        except Exception as e:
            self.logger.error(f"LLM request failed: {type(e).__name__}: {e}")
            return None

    def play_audio(self, audio_file, amplified=False, log=True):
        """Play a WAV file and block until it has ended. A pause does not stop it: use :meth:`play_audio_async`."""
        sound = self._read_audio_file(audio_file, amplified)
        if sound is None:
            return
        speech = SpeechTiming()
        finished = False
        try:
            with speech:
                self.device.play_audio_bytes(*sound)
            finished = True
        finally:
            self._emit_turn_event(speech.event(interrupted=not finished))
        if log:
            self.log_utterance(speaker='robot', text=f'plays {audio_file}')

    async def play_audio_async(self, audio_file, amplified=False, log=True):
        """Play a WAV file while the rest of the session keeps running.

        A pause stops the file, and it plays again from the start after resume. On a device that cannot stop
        audio the file finishes instead, and this returns after resume.
        """
        sound = self._read_audio_file(audio_file, amplified)
        if sound is None:
            return
        play = functools.partial(self._play_sound, *sound)
        control = await self._active_control()
        if control is None:
            await play()
        elif Playback.can_stop(self.device):
            await control.run(play)
        else:
            await control.wait_until_running()
            await play()
            await control.wait_until_running()
        if log:
            self.log_utterance(speaker='robot', text=f'plays {audio_file}')

    async def _play_sound(self, audio, sample_rate):
        playback = Playback(self.device)
        speech = SpeechTiming()
        finished = False
        try:
            with speech:
                playing = asyncio.ensure_future(asyncio.to_thread(playback.play, audio, sample_rate))
            try:
                await asyncio.shield(playing)
                finished = True
            except asyncio.CancelledError:
                playback.cancel()
                if Playback.can_stop(self.device):
                    # Wait for the silence, so that a repeated stop cannot end the next audio.
                    await asyncio.wait({playing}, timeout=Playback.STOP_TIMEOUT)
                raise
        finally:
            self._emit_turn_event(speech.event(interrupted=not finished))

    def _read_audio_file(self, audio_file, amplified=False):
        """Return the audio and sample rate of a 16-bit WAV file, or None (and log an error) when it does not exist."""
        if not exists(audio_file):
            self.logger.error(f"Audio file not found: {audio_file}")
            return None
        with wave.open(audio_file, 'rb') as wf:
            sample_width = wf.getsampwidth()
            if sample_width != 2:
                raise ValueError("WAV file is not 16-bit audio. Sample width = {} bytes.".format(sample_width))
            audio = wf.readframes(wf.getnframes())
            return _amplify_audio(audio) if amplified else audio, wf.getframerate()

    def play_animation(self, animation_name, run_async=False):
        self.device.play_animation(animation_name, run_async=run_async)

    def play_motion(self, motion_name):
        self.device.play_motion_sequence(motion_name)

    async def start_controls(self, bus: EventBus | None = None) -> None:
        """Start the pause/skip controls on ``bus`` (the session's), or on a bus of their own.

        SessionManager calls this with its session bus. Without a SessionManager the
        controls are started on their own bus at the first ``say``/``listen``.
        """
        if self.control is None:
            return
        await self.control.stop()  # restart cleanly if they were already running on another bus
        if bus is None:
            bus = EventBus()
            bus.set_loop(asyncio.get_running_loop())
        await self.control.start(bus)

    async def stop_controls(self) -> None:
        if self.control is not None:
            await self.control.stop()

    async def _active_control(self):
        """The started controls, or None when no controls are configured."""
        control = getattr(self, "control", None)
        if control is not None and not control.started:
            await self.start_controls()
        return control

    def disconnect(self):
        if getattr(self, "control", None) is not None:
            for source in self.control.sources:
                source.stop()
        self.tts_provider.close()
        if getattr(self, "vad_provider", None) is not None:
            self.vad_provider.close()
        self.device.disconnect()
        if self.vector_store is not None:
            self.vector_store.close()
        if self.screen_provider is not None:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.screen_provider.close())
            except RuntimeError:
                asyncio.run(self.screen_provider.close())

    def set_interaction_conf(self, interaction_conf: InteractionConfig):
        self.interaction_conf = interaction_conf
        self.control = SessionControl(interaction_conf.controls) if interaction_conf.controls else None
