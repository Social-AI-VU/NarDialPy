import json
import logging
import re

from nardial.providers.device import DeviceAdapter
from nardial.providers.tts import TTSProvider
from nardial.providers.nlu import (
    NLUProvider, NLUResult,
    INTENT_YESNO_YES, INTENT_YESNO_NO, INTENT_YESNO_DONTKNOW,
)
from nardial.providers.nlu.keywords import match_yesno
from nardial.providers.llm import LLMProvider
from nardial.providers.vector_store import VectorStoreProvider
from nardial.providers.screen import ScreenProvider
from nardial.providers.vad import VADProvider
from nardial.interaction_orchestrator import InteractionOrchestrator, InteractionConfig
from nardial.session_log import nlu_attempt

logger = logging.getLogger(__name__)


class ConversationAgent:
    """
    High-level interface for running conversational interactions with a user.

    This class wraps the lower-level `InteractionOrchestrator` and provides
    convenient methods for:
    - Speaking (`say`)
    - Playing audio and animations
    - Asking different types of questions (yes/no, open, options)
    - Calling LLMs (e.g., GPT) for reasoning or post-processing

    Parameters
    ----------
    device : DeviceAdapter
        The device adapter (e.g., DesktopAdapter, PepperAdapter) that handles I/O.
    tts_provider : TTSProvider
        The TTS provider used to synthesize and play speech.
    nlu_provider : NLUProvider
        The NLU provider used to capture and interpret user input.
    llm_provider : LLMProvider, optional
        Large-language-model provider for generative responses.
    vector_store : VectorStoreProvider, optional
        Vector store for retrieval-augmented generation.
    screen_provider : ScreenProvider, optional
        Browser-based display provider.  When supplied, the robot's spoken text
        and the user's recognised speech are pushed to the screen automatically.
        Dialog authors may also use display moves (``show_image``, ``show_video``,
        ``show_iframe``, ``show_html``, ``black_screen``) and input moves
        (``wait_for_web_input``) in JSON dialogs.
    int_config : InteractionConfig, optional
        Configuration for behavioral parameters. If not provided, defaults are used.
    vad_provider : VADProvider, optional
        Voice activity detection used to stop listening shortly after the user stops
        speaking, for listens with ``vad_endpointing`` on (see ``InteractionConfig``).

    Notes
    -----
    Ensure all required external services are running before using this class.
    """

    def __init__(self, device: DeviceAdapter, tts_provider: TTSProvider,
                 nlu_provider: NLUProvider, llm_provider: LLMProvider | None = None,
                 vector_store: VectorStoreProvider | None = None,
                 screen_provider: ScreenProvider | None = None,
                 int_config: InteractionConfig = None,
                 vad_provider: VADProvider | None = None):
        self.orchestrator = InteractionOrchestrator(
            device=device,
            tts_provider=tts_provider,
            nlu_provider=nlu_provider,
            llm_provider=llm_provider,
            vector_store=vector_store,
            screen_provider=screen_provider,
            int_config=int_config,
            vad_provider=vad_provider,
        )
        # Full NLU result of the last attempt of the last ask_* call, so callers can read the intent/entities.
        self.last_nlu_result: NLUResult | None = None
        # Every listen attempt of the last ask_* call ({"timestamp", "transcript", "intent"}), for the session log.
        self.last_attempts: list[dict] = []

    async def _listen_attempt(self, find_intent=None, **kwargs) -> NLUResult:
        """Listen once and remember the result in ``last_nlu_result`` and ``last_attempts``.

        ``find_intent(transcript)`` finds the intent when the NLU provider only gives text.
        """
        result = await self.orchestrator.listen(**kwargs)
        if find_intent is not None and result.transcript and not result.intent:
            result.intent = find_intent(result.transcript)
        self.last_nlu_result = result
        self.last_attempts.append(nlu_attempt(result))
        return result

    async def say(self, text, **kwargs):
        """
        Speak a piece of text using the configured TTS provider.

        Parameters
        ----------
        text : str
            The text to be spoken aloud.
        """
        await self.orchestrator.say(text, **kwargs)

    def play_audio(self, audio_file):
        """
        Play a pre-recorded audio file and block until it has ended.

        Nothing else in the session runs in the meantime, and a pause does not stop the file.
        In async code, use ``play_audio_async()`` instead.

        Parameters
        ----------
        audio_file : str
            Path to an audio file.
        """
        self.orchestrator.play_audio(audio_file)

    async def play_audio_async(self, audio_file):
        """
        Play a pre-recorded audio file while the rest of the session keeps running.

        A pause stops the file, and it plays again from the start after resume. On a device
        that cannot stop audio, the file finishes and this returns after resume.

        Parameters
        ----------
        audio_file : str
            Path to an audio file.
        """
        await self.orchestrator.play_audio_async(audio_file)

    def play_motion_sequence(self, motion_sequence_file):
        """
        Execute a predefined motion sequence (if supported by the device).

        Parameters
        ----------
        motion_sequence_file : str
            Path to a motion sequence file.
        """
        self.orchestrator.play_motion(motion_sequence_file)

    def play_animation(self, animation_name, run_async=False):
        """
        Trigger an animation on the current device. No-op on devices that do not
        support animations (e.g., Desktop).

        Parameters
        ----------
        animation_name : str
            Name of the animation (device-specific key).
        run_async : bool, optional
            Whether to run the animation without blocking execution.
        """
        self.orchestrator.play_animation(animation_name, run_async=run_async)

    async def ask_yesno(self, question, max_attempts=1, timeout=None, listen_settings=None, **kwargs):
        """
        Ask a yes/no question and interpret the response via the NLU provider.

        When the provider gives no intent, as with Whisper, the answer is recognised from its text
        with the yes/no synonyms of ``InteractionConfig.language``.

        Parameters
        ----------
        question : str
            The question to ask the user.
        max_attempts : int, optional
            Number of retries if no valid answer is detected.
        timeout : float, optional
            Seconds to listen for an answer. Defaults to ``InteractionConfig.listen_timeout``.
        listen_settings : dict, optional
            The move's listen settings (e.g. ``{"keyword_shortcut": False}``); see ``nardial.listen_settings``.

        Returns
        -------
        str or None
            One of: "yes", "no", "dontknow", or None if no valid response.
        """
        interaction_conf = self.orchestrator.interaction_conf
        keywords = interaction_conf.get_yesno_keywords()

        def find_intent(transcript):
            settings = interaction_conf.resolve_listen_settings("ask_yesno", listen_settings)
            return match_yesno(transcript, keywords, settings.keyword_max_words)

        self.last_nlu_result = None
        self.last_attempts = []
        attempts = 0
        while attempts < max_attempts:
            await self.say(question, **kwargs)
            result = await self._listen_attempt(timeout=timeout, context={'answer_yesno': 1},
                                                listen_type="ask_yesno", keywords=keywords,
                                                listen_settings=listen_settings, find_intent=find_intent)
            if result.intent:
                logger.info(f'context: answer_yesno, recognized_intent: {result.intent}')
                if result.intent == INTENT_YESNO_YES:
                    return "yes"
                elif result.intent == INTENT_YESNO_NO:
                    return "no"
                elif result.intent == INTENT_YESNO_DONTKNOW:
                    return "dontknow"
            if result.interrupted:
                break  # stopped by pause/skip: continue the dialog instead of asking again
            attempts += 1
        return None

    async def ask_open(self, question, max_attempts=2, timeout=None, context=None, listen_settings=None,
                       listen_type="ask_open", keywords=None, **kwargs):
        """
        Ask an open-ended question and return the user's spoken response.

        Parameters
        ----------
        question : str
            The question to ask.
        max_attempts : int, optional
            Number of retries if no response is captured.
        timeout : float, optional
            Seconds to listen for an answer. Defaults to ``InteractionConfig.listen_timeout``.
        context : optional
            NLU context passed to the listening function (e.g. Dialogflow contexts).
        listen_settings : dict, optional
            The move's listen settings; see ``nardial.listen_settings``.
        listen_type : str, optional
            Recognition type whose ``InteractionConfig.listen_settings`` apply (used by ``ask_options``).
        keywords : dict, optional
            Expected answers for the keyword shortcut, as ``{label: [phrases]}``.

        Returns
        -------
        str or None
            The recognized user response, or None if no input is captured.
            The full NLU result (intent, entities) is kept in ``last_nlu_result``.
        """
        self.last_nlu_result = None
        self.last_attempts = []
        attempts = 0
        while attempts < max_attempts:
            await self.say(question, **kwargs)
            result = await self._listen_attempt(
                context={str(context): 1} if context else None, timeout=timeout,
                listen_type=listen_type, keywords=keywords, listen_settings=listen_settings,
            )
            if result.intent:
                logger.info(f'context: {context}, recognized_intent: {result.intent}')
            if result.transcript:
                return result.transcript
            if result.interrupted:
                break  # stopped by pause/skip: continue the dialog instead of asking again
            attempts += 1
        return None

    async def ask_options(self, question, options, max_attempts=2, timeout=None, listen_settings=None, **kwargs):
        """
        Ask a question and match the response against a set of predefined options.

        Parameters
        ----------
        question : str
            The question to ask.
        options : list of str
            List of expected keywords/options to match against the response.
        max_attempts : int, optional
            Number of retries.
        timeout : float, optional
            Seconds to listen for an answer. Defaults to ``InteractionConfig.listen_timeout``.
        listen_settings : dict, optional
            The move's listen settings; see ``nardial.listen_settings``.

        Returns
        -------
        str or None
            The matched option, or None if no match is found.

        Notes
        -----
        An option matched by the keyword shortcut is returned as is. Otherwise matching is
        case-insensitive and based on substring presence.
        """
        answer = await self.ask_open(question, max_attempts=max_attempts, timeout=timeout,
                                     listen_settings=listen_settings, listen_type="ask_options",
                                     keywords={opt: [opt] for opt in options}, **kwargs)
        if self.last_nlu_result is not None and self.last_nlu_result.intent in options:
            return self.last_nlu_result.intent
        if answer:
            answer_lower = answer.lower()
            for opt in options:
                if opt.lower() in answer_lower:
                    return opt
        return None

    async def extract_topics_with_llm(self, raw_topics):
        """
        Extract concise topic keywords from a list of raw user utterances.

        This method uses the LLM to condense free-form text into 1–2 keyword(s)
        per input item. If the LLM fails, a local heuristic fallback is used.

        Parameters
        ----------
        raw_topics : list of str
            Raw topic descriptions (often full sentences).

        Returns
        -------
        list of str
            De-duplicated list of lowercase topic keywords.
        """

        def _heuristic(lines):
            if not lines:
                return []
            stop = {
                "the", "a", "an", "and", "or", "but", "if", "then", "than", "that", "this", "these", "those",
                "i", "you", "he", "she", "it", "we", "they", "me", "my", "mine", "your", "yours", "his", "her", "its", "our", "ours", "their", "theirs",
                "to", "in", "on", "at", "from", "for", "with", "about", "as", "of", "is", "are", "was", "were", "be", "been", "am", "do", "does", "did",
                "yes", "no", "maybe", "okay", "ok", "yeah", "yep", "nope", "uh", "um", "favorite", "favourite", "because", "thing", "things", "think"
            }
            out, seen = [], set()
            for t in lines:
                words = re.findall(r"[A-Za-z]+", str(t).lower())
                picked = [w for w in words if len(w) > 2 and w not in stop]
                if not picked and words:
                    picked = [words[0]]
                for w in picked[:2]:
                    if w not in seen:
                        out.append(w)
                        seen.add(w)
            return out

        raw_topics = [str(x) for x in (raw_topics or []) if str(x).strip()]
        if not raw_topics:
            return []
        try:
            prompt = (
                "You will receive a JSON array of phrases. For each item, extract 1-2 concise English keywords "
                "(single words, lowercase). Avoid function words; these are the topics of interest of the user; prefer specific nouns (e.g., 'oak', 'garden', 'dogs', 'elephants'). "
                "Return ONLY a JSON array of unique keywords (strings), no explanations.\n"
                f"INPUT: {json.dumps(raw_topics, ensure_ascii=False)}\nOUTPUT:"
            )
            # Sent as the user prompt: the LLM providers do not call the LLM without a message.
            text = await self.orchestrator.request_from_llm(user_prompt=prompt)
            # Some models put the list in a ```json code block.
            data = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip()))
            if not isinstance(data, list):
                raise ValueError("The LLM did not return a JSON list")
            out, seen = [], set()
            for item in data:
                if not isinstance(item, str):
                    continue
                w = re.sub(r"[^A-Za-z]+", "", item.lower())
                if len(w) > 2 and w not in seen:
                    out.append(w)
                    seen.add(w)
            return out or _heuristic(raw_topics)
        except Exception:
            return _heuristic(raw_topics)

    async def ask_llm(self, user_prompt, context_messages, system_prompt, rag_enabled: bool = False,
                index_name: str | None = None, rag_query: str | None = None):
        """
        Send a request to the configured LLM and return the response.

        Parameters
        ----------
        user_prompt : str or None
            The user's input or query, sent as the last user message. None when it is
            already the last message in ``context_messages``.
        context_messages : list
            Conversation history or additional context.
        system_prompt : str
            Instruction defining the assistant's behavior.
        rag_enabled : bool, optional
            Whether to augment the request with context from the configured vector store.
        index_name : str, optional
            Vector store index to query. Overrides the provider's default when set.
        rag_query : str, optional
            Text to search the vector store with. Defaults to ``user_prompt``.

        Returns
        -------
        Any
            The parsed response from the LLM.
        """
        return await self.orchestrator.request_from_llm(
            user_prompt,
            context_messages,
            system_prompt,
            rag_enabled=rag_enabled,
            index_name=index_name,
            rag_query=rag_query,
        )

    async def show_image(self, src: str) -> None:
        """Display an image on the screen, if a screen provider is configured.

        Parameters
        ----------
        src : str
            Local file path (relative to the static directory) or a full URL.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_image(src)

    async def show_video(self, src: str) -> None:
        """Display a video on the screen, if a screen provider is configured.

        Parameters
        ----------
        src : str
            Local file path or an embeddable URL.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_video(src)

    async def show_iframe(self, url: str) -> None:
        """Embed a URL in an iframe on the screen, if a screen provider is configured.

        Parameters
        ----------
        url : str
            The URL to embed.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_iframe(url)

    async def show_html(self, html: str) -> None:
        """Render a raw HTML snippet on the screen, if a screen provider is configured.

        Parameters
        ----------
        html : str
            The HTML to inject into the display area.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_html(html)

    async def show_buttons(self, options: list[str]) -> None:
        """Display clickable buttons on the screen, if a screen provider is configured.

        Parameters
        ----------
        options : list of str
            Button labels.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_buttons(options)

    async def show_text_input(self, prompt: str = "") -> None:
        """Show a text-input field on the screen, if a screen provider is configured.

        Parameters
        ----------
        prompt : str
            Placeholder / hint text for the input field.
        """
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.show_text_input(prompt)

    async def hide_input(self) -> None:
        """Hide the current input widget on the screen, if a screen provider is configured."""
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.hide_input()

    async def black(self) -> None:
        """Set the screen to black/blank, if a screen provider is configured."""
        if self.orchestrator.screen_provider is not None:
            await self.orchestrator.screen_provider.black()

