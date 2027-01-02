# NarDialPy Developer Flow

This document explains how NarDialPy turns authored JSON files into a running conversation. It is intended for developers who need to change the runtime, add move types, add dialog selection logic, or implement new providers.

## End-to-end Runtime Path

At a high level, a session moves through these layers:

```text
JSON dialog files
  -> authoring loader/factory
  -> MiniDialog objects with move dictionaries
  -> DialogRegistry (indexed by id / type / attrs)
  -> SessionManager: resolve_agenda() over the session agenda
  -> EligibilityPolicy / eligibility rules (per-slot + final safety-net gate)
  -> MiniDialog.run()
  -> move dispatch handlers
  -> ConversationAgent convenience API
  -> InteractionOrchestrator
  -> providers: device, TTS, NLU, LLM, vector store, screen
  -> ConversationState persistence
```

The most important files are:

| Area | Main files |
| --- | --- |
| JSON loading and validation | `src/nardial/authoring/loader.py`, `src/nardial/authoring/factory.py` |
| Move constants and move data classes | `src/nardial/moves.py` |
| Runtime dialog classes and move execution | `src/nardial/mini_dialogs.py` |
| Dialog registry (indexed lookup) | `src/nardial/dialog_registry.py` |
| Eligibility rules and policy | `src/nardial/eligibility.py` |
| Agenda items, resolver, session plans | `src/nardial/agenda/*.py` |
| Session execution and persistence | `src/nardial/session_manager.py`, `src/nardial/conversation_state.py` |
| High-level agent API | `src/nardial/conversation_agent.py` |
| Provider orchestration | `src/nardial/interaction_orchestrator.py` |
| Provider protocols and implementations | `src/nardial/providers/**` |
| Web/screen events | `src/nardial/events/**`, `src/nardial/providers/screen/**` |

## JSON Files to Dialog Objects

Dialog authors write one dialog object, or an array of dialog objects, in JSON. Examples live in `examples/dialog_json/` and `robotstories_en/`.

`load_dialogs(path_or_dir)` in `authoring/loader.py` accepts either a single JSON file or a directory. If a directory is passed, it loads every `.json` file directly inside that directory. Each JSON object is sent to `DialogFactory.from_json()`.

`DialogFactory` validates the shared fields, normalizes `variable_dependencies`, keeps moves as dictionaries, then looks the JSON `type` up in the dialog type registry (`dialog_types.py`) and delegates the type-specific work to that class's `validate_doc()` / `from_doc()` / `to_doc()` hooks. The built-in types register themselves in `mini_dialogs.py`:

| JSON `type` | Runtime class | Required type-specific fields |
| --- | --- | --- |
| `functional` | `FunctionalDialog` | `functional_type` |
| `narrative` | `NarrativeDialog` | `thread`, `position` |
| `chitchat` | `ChitchatDialog` | optional `topics` |
| `llm_based` | `LLMDialog` | `prompt`, optional LLM settings |

Custom dialog types are subclasses registered under a new `type` string, either in Python or from a `define_type` JSON document (see "Adding a New Dialog Type" below). `define_type` docs live in their own files and are loaded with `load_dialog_types(path_or_dir)`, which must run before `load_dialogs()`. It registers them parents before children, whatever the file/doc order, and returns `(type classes, errors)`. The two are kept strictly apart: `load_dialogs()` reports a `define_type` doc as an error and skips it without registering it, and `load_dialog_types()` does the same for anything that isn't a `define_type` doc. Registered types are global to the process.

Important design detail: normal move JSON is not converted into move objects at load time. It stays as dictionaries in `MiniDialog.moves`. Individual handlers convert a move dictionary with `MoveX.from_dict()` when they need typed access.

## Moves

Moves are the steps inside a dialog. Move type constants and typed helper classes are defined in `moves.py`.

The runtime dispatcher is `MiniDialog._dispatch_move()` in `mini_dialogs.py`. It reads the move `type` and calls a handler such as `handle_move_say()`, `handle_move_ask_open()`, or `handle_move_show_image()`.

Common move families:

| Move family | JSON types | Runtime behavior |
| --- | --- | --- |
| Speech | `say`, `say_options` | Speak fixed text or a random option through `ConversationAgent.say()` |
| Questions | `ask_yesno`, `ask_open`, `ask_options` | Speak a question, listen through NLU, store answer/history, optionally set user-model variables |
| LLM | `ask_llm` | Run a bounded multi-turn LLM exchange |
| Branching | `branch` | Run nested moves based on `current_outcome` or a user-model variable |
| Device/media | `play`, `motion_sequence`, `animation` | Play audio or trigger device motion/animation |
| Timing | `timed_wait` | Wait for a number of seconds |
| Screen output | `show_image`, `show_video`, `show_iframe`, `show_html`, `black_screen` | Call the configured screen provider |
| Screen input | `wait_for_web_input` | Show buttons, subscribe to web input events, resolve by button value or timeout |

Question moves can update runtime state:

- `set_variable` stores an extracted answer in `user_model`.
- `add_interest` or `add_interest_from_answer` appends to `topics_of_interest`.
- `outcomes` and `default_outcome` set `MiniDialog.current_outcome`.
- `llm_followup` asks the LLM for a follow-up and speaks it, or `llm_followup_fallback` when the LLM gives none. The LLM gets the prompt with its variables filled in, and the session history as `assistant` and `user` messages (`MiniDialog._history_as_messages()`). Robot events in `NON_SPEECH_TYPES` and system events are left out, except the input in `SCREEN_INPUT_TYPES`. A new move type whose robot event is not speech belongs in `NON_SPEECH_TYPES`.

Branching depends on these values. A `branch` move chooses `cases[current_outcome]` by default, or `cases[user_model[on]]` when `on` names another variable.

## Dialog Eligibility

Eligibility is expressed as small, composable `EligibilityRule`s in `eligibility.py`: `ExcludeIfSeenRule` (participant- or session-scoped), `DependencyMetRule`, `VariableDependencyMetRule`, `NarrativeOrderingRule`. Each dialog class declares its own `DEFAULT_ELIGIBILITY` list of rules (see `mini_dialogs.py`) -- e.g. `FunctionalDialog` deliberately omits `ExcludeIfSeenRule` so greetings/farewells re-run every session.

An `EligibilityPolicy` bundles rules together and evaluates them against a context exposing `registry`/`completed_ids`/`session_completed_ids`/`user_model`/`session_index` -- either the full `AgendaContext` (`agenda/items.py`) or the lighter `EligibilityContext`. The free function `is_dialog_eligible(dialog, context, policy=None)` in `eligibility.py` is the single entry point: it falls back to the dialog's own `DEFAULT_ELIGIBILITY` when no explicit `policy` is given.

`session_index` is the 1-indexed session number (`SessionManager` fills it in with the same number it uses to pick a session-plan template; `None` when unknown). The built-in rules don't use it; it's there for custom rules.

Rules are also registered by name so they can be written in JSON. The built-in names are `exclude_if_seen`, `dependency_met`, `variable_dependency_met` and `narrative_ordering`. Anything else is left to package users to write as custom rules. `build_rule(spec)` turns a spec into a rule instance. A spec is either a bare name (`"dependency_met"`) or an object with a `"rule"` name plus that rule's params (`{"rule": "exclude_if_seen", "scope": "session"}`). `rule.to_dict()` is the inverse. Unknown names and bad params raise `ValueError`.

To add a rule, subclass `EligibilityRule` and register it:

```python
from nardial.eligibility import EligibilityRule, register_rule

@register_rule("user_model_contains")
class UserModelContains(EligibilityRule):
    def __init__(self, variable, item):
        self.variable = variable
        self.item = item

    def is_eligible(self, dialog, context):
        return self.item in (context.user_model.get(self.variable) or [])

    def to_dict(self):
        return {**super().to_dict(), "variable": self.variable, "item": self.item}
```

By default `from_dict(params)` passes the params straight to the constructor. Override it when a param needs converting, as `ExcludeIfSeenRule` does for `scope`. Raise `ValueError` from the constructor for bad params; `build_rule` reports it with the rule name. A custom rule must be registered (imported) before any JSON that names it is loaded. Keep rules stateless, because one instance is shared by every dialog that uses it.

By default, a dialog is eligible only when:

- Its `dialog_id` has not already been completed (except functional dialogs, which have no `ExcludeIfSeenRule`).
- Every `dependencies` entry appears in the completed dialog IDs.
- Every `variable_dependencies` entry is met by the user model (except functional dialogs, which have no `VariableDependencyMetRule`). A required variable must be set, and `is`/`is_not` compare its value as text, without capitals (`variable_dependency_met()`).
- For `NarrativeDialog`, every lower `position` in the same `thread` has a completed dialog, and no other dialog at its own `position` is completed. Dialogs at one position are versions of one chapter. This looks at the completions of all sessions, also for a custom type that may run again.

`load_dialog_registry()` runs `check_story()` (`authoring/checks.py`) and logs a warning for each story that may get stuck, such as a chapter without a default version or a condition on a value that no question can give. These are not load errors. Add new checks for authors there.

`SessionManager.run_async()` calls `is_dialog_eligible()` as a final safety-net gate on every dialog `resolve_agenda()` yields. It's a genuine gate, not a redundant check: a plain dialog-id agenda entry resolves via `DialogRef`, which ignores eligibility entirely, so this is what actually skips already-completed dialogs for a `list[str]` agenda. Slot-based agenda items (see below) additionally check eligibility themselves while picking a candidate.

## Dialog Registry

`DialogRegistry.build(dialogs)` (`dialog_registry.py`) indexes a flat list of `MiniDialog` objects by `dialog_id`, by `DIALOG_TYPE`, and by each class's declared `INDEX_ATTRS` (e.g. `ChitchatDialog.topics`, `NarrativeDialog.thread`, `FunctionalDialog.functional_type` via a property). `get_by_id`/`get_by_type`/`get_by_attr` never raise -- they return `None`/`[]` on a miss. `load_dialog_registry(path_or_dir)` in `authoring/loader.py` builds one directly from JSON, isolating per-file/per-doc load errors the same way `load_dialogs()` does.

## Agenda Items and Resolution

For a plain-language, example-driven introduction to this system aimed at application developers (rather than runtime internals), see [AGENDA_SYSTEM_GUIDE.md](AGENDA_SYSTEM_GUIDE.md).

`SessionManager` receives:

- `session_agenda`: an ordered list whose entries can be a plain dialog id string, an agenda item dict, or an `AgendaItem` instance.
- `agent`: a configured `ConversationAgent`.
- `dialog_json_path`: a JSON file or directory containing dialog definitions.
- `dialog_types_path`: optional JSON file or directory of `define_type` docs, loaded (via `load_dialog_types()`) before `dialog_json_path`.
- `participant_id`: optional persistent user identifier.
- `session_plan_path`: optional path to a `SessionPlan` that picks a per-session-number agenda instead (see below).
- `session_index`: optional 1-based session number override, used when picking a `SessionPlan` template instead of the auto-detected session number.
- `reset_history_from_session`: optional 1-based session number; when set, removes this participant's persisted history from that session number onward before the new session starts, after making a copy (see "Conversation State" below).
- `returning_participant`: `"continue"` (default), `"repeat_session"` or `"start_over"`; what happens when this participant did a session before (see "Returning participants" below).
- `resume`: when `True`, reuses an incomplete session (one without a completed `session_end` event, e.g. left behind by Ctrl+C or a crash) instead of starting a new one, excludes the dialogs it already ran from the rest of this run, and continues at the agenda position where it stopped (see "Resuming on the agenda" below).

During initialization: dialog JSON is loaded into a `DialogRegistry`; `ConversationState` is created and prior participant continuity is restored when possible; if `reset_history_from_session` or `returning_participant="start_over"` is set, history is truncated or removed first; a new session ID is created -- or, if `resume` is `True` and an incomplete session is found, that session's ID is reused instead; if `session_plan_path` is set, it overrides `session_agenda` with the template for this session number (`session_index`, when set, overrides the auto-detected number used to pick that template).

`coerce_agenda_item()` (`agenda/items.py`) normalizes any raw agenda entry into an `AgendaItem` via manual type-string dispatch:

| JSON `type` | Class | Resolves to |
| --- | --- | --- |
| `dialog_ref` (or a bare string) | `DialogRef` | the dialog with that id, or `None` if missing (ignores eligibility) |
| `narrative_slot` | `NarrativeSlot` | the lowest-position eligible dialog in `thread`; at one position, the most specific version goes first (`version_priority()`: variable conditions, and a dependency on one of several versions of a chapter), then a random tiebreak. Logs why when the story is stuck |
| `chitchat_slot` | `ChitchatSlot` | the eligible `ChitchatDialog` with the most topic overlap with `topics_of_interest`; optional `topics_filter`, and `include_types`/`exclude_types` filtering by exact `TYPE_NAME` (exclude wins) |
| `functional_slot` | `FunctionalSlot` | a random eligible `FunctionalDialog` of `functional_type` |
| `llm_dialog_ref` | `LLMDialogRef` | a specific `LLMDialog` by id, optionally with `max_turns`/`duration` overrides (shallow-copied) |

Each slot type carries a `SlotBounds` (`agenda/slot_bounds.py`: `count_min`/`count_max`/`duration_min`/`duration_max`, default "resolve exactly once") controlling how many times it may resolve within one agenda pass; `DialogRef`/`LLMDialogRef` have no `bounds` and always resolve at most once.

`resolve_agenda(items, context)` (`agenda/resolver.py`) is a generator that walks the coerced agenda in order, re-queueing bounded items until their `count_max`/`duration_max` ceiling is hit or their `count_min`/`duration_min` floor is met -- ceilings always win over floors. A `None` resolution is skipped, never re-queued. The caller (`SessionManager.run_async()`) calls `context.mark_completed(dialog.dialog_id)` between yields so a re-queued item sees updated eligibility next time.

Periodic inserts (`PeriodicInsert`, `agenda/periodic.py`) put one of a set of selected dialogs between the other dialogs every `every_seconds` or every `every_dialogs`. They come from two places: a bounded item's `periodic` option (JSON `"periodic": {...}` on `narrative_slot`/`chitchat_slot`/`functional_slot`, a `ValueError` on other types; custom `AgendaItem`s set `self.periodic`), and the agenda-wide `inserts` passed to `resolve_agenda(items, context, inserts=...)` by `SessionManager(inserts=...)` or a session plan template's `"inserts"` (which replaces the manager's own when not `None`). `resolve_agenda()` keeps an `InsertState` per periodic item (created at its first resolve) and an `AgendaInsert` per agenda-wide insert (started at the beginning, or after the dialog named by `start_after`; stopped before `stop_before`). Before resolving a periodic item it asks the item's state whether an insert is due, and yields the next of `dialog_ids` (rotating) instead of resolving; otherwise, after resolving, `_agenda_gap()` gives agenda-wide inserts their chance before the resolved dialog is yielded. A `last_was_insert` flag keeps inserts from running back to back, so at most one runs per gap, the item's own first. Each yielded non-insert dialog is passed to `dialog_finished()` (which applies `exclude_types`). `min_inserts` makes `InsertState._advance()` catch up instead of skipping, and `remaining_inserts()` yields the missing ones when a period ends: the item ends (bounds reached or `resolve()` returned `None`), `stop_before` is reached, or the agenda ends. It gives up after a full round of dialog ids that can't run. A missing or ineligible insert is skipped with a warning and doesn't count towards `min_inserts`/`max_inserts`. Inserts don't count towards `count_min`/`count_max`; their time counts towards `duration_min`/`duration_max`. All this state is local to one `resolve_agenda()` pass, like run counts, so a reused agenda starts fresh.

If `session_agenda` is empty, `SessionManager` runs every loaded dialog in loaded order.

## Session Plans

`SessionPlan`/`SessionTemplate` (`agenda/session_plan.py`) let a `SessionManager` pick a different agenda per session number instead of a single fixed `session_agenda`. `load_session_plan(path)` loads one from JSON (never raises; returns `(plan, errors)`). `SessionPlan.get_template(session_number)` picks the exact `session_index` match, or falls back to the highest-indexed template as a steady-state agenda once `session_number` exceeds every authored template. `SessionManager`'s own `session_index` constructor parameter, when set, overrides the auto-detected `session_number` passed into `get_template()`.

## Running Eligible Dialogs

`SessionManager.run()` wraps `run_async()` with setup and cleanup.

Inside `run_async()`:

1. A session-scoped `EventBus` is created and bound to the running asyncio loop.
2. If a screen provider supports `set_event_bus()`, the bus is passed into it.
3. `iter_agenda_steps(session_agenda, context, inserts=...)` yields dialogs one at a time; each is checked with `is_dialog_eligible()` as a final safety-net gate (see "Dialog Eligibility" above), plus an explicit `dialog.dialog_id in self._resume_completed_ids` check -- the latter is what makes a resumed session (`resume=True`) skip its already-run dialogs even for dialog types with no `ExcludeIfSeenRule` of their own (e.g. `FunctionalDialog`); outside of a resume, `_resume_completed_ids` is empty, so a functional dialog can run more than once per session. Periodic inserts skip this gate, because the insert just checked their eligibility itself.
4. Eligible dialogs are marked in `ConversationState` and receive the shared event bus.
5. `dialog.run(agent, session_history, topics_of_interest, user_model)` is awaited.
6. Dialog start/end events are appended to `session_history`.
7. The dialog ID is added to `completed_dialogs`, and `context.mark_completed()` keeps the `AgendaContext` in sync so re-queued slot items see it.
8. At the end, topics are condensed through the LLM when available, events are stored, the session is ended, and state is saved.

The same mutable `session_history`, `topics_of_interest`, and `user_model` objects are passed into each dialog. That is how moves in one dialog can affect later eligibility, personalization, and final persistence.

## MiniDialog Runtime

`MiniDialog.run()` is the core move loop:

```text
for each move in self.moves:
    await self._dispatch_move(move)
```

Before the move loop, `run()` calls `_execute_prerequisites()` when the dialog has `prerequisites` (a list of dicts, kept as loaded from JSON). Each entry is either:

- `{"execute": name, "args": ...}`: looks `name` up in `MiniDialog._function_registry` and calls it synchronously. A list `args` is unpacked; any other value is passed as one argument; no `args` means no arguments. Functions are added to the registry with the `@MiniDialog.register(name)` decorator. The registry is a class attribute shared by all dialogs in the process.
- `{"set_variable": {...}}`: `user_model.update(...)` with the given object.

Failures (an unregistered name, an exception in the function, a non-object `set_variable`) are logged and skipped, so the remaining prerequisites and the dialog still run. Prerequisites run after eligibility has been checked, so they can't make the dialog itself eligible.

The dialog keeps runtime references to:

- `conversation_agent`: the high-level agent for speech, NLU, LLM, media, motion, and screen helpers.
- `session_history`: list of robot/user/system events.
- `topics_of_interest`: participant interests accumulated during this session.
- `user_model`: participant variables used for personalization and eligibility.
- `current_outcome`: the last resolved outcome for branching.
- `_bus`: the session event bus used by web input moves.

Text personalization happens in `handle_move_say()` and `handle_move_say_options()` by replacing `%variable%` placeholders with values from `user_model`.

Character voices are resolved per move through the optional top-level JSON `characters` object. A move can set `character`, and `_get_voice_settings()` passes the character's `voice_settings` into TTS through the agent/orchestrator.

## ConversationAgent

`ConversationAgent` is a small high-level wrapper around `InteractionOrchestrator`. Dialog code should usually call the agent, not providers directly.

It exposes task-level methods:

- `say(text, **kwargs)`
- `ask_yesno(question, max_attempts=1, **kwargs)`
- `ask_open(question, max_attempts=2, **kwargs)`
- `ask_options(question, options, max_attempts=2, **kwargs)`
- `ask_llm(user_prompt, context_messages, system_prompt, rag_enabled=False, index_name=None, rag_query=None)`
- `play_audio_async()`, which a pause can stop, and `play_audio()`, which blocks the event loop until the file has ended
- `play_motion_sequence()`, `play_animation()`
- screen helpers such as `show_image()`, `show_buttons()`, `hide_input()`, `black()`

Question helpers combine speech and listening. For example, `ask_open()` says the question, then calls `orchestrator.listen()` and returns the transcript. `ask_yesno()` additionally maps NLU intents to `"yes"`, `"no"`, or `"dontknow"`.

## InteractionOrchestrator

`InteractionOrchestrator` is the boundary between dialog logic and concrete services.

It owns:

- `device`
- `tts_provider`
- `nlu_provider`
- optional `llm_provider`
- optional `vector_store`
- optional `screen_provider`
- `InteractionConfig`

`say()` sends text to `tts_provider.speak()` in a worker thread, optionally triggers device speaking animation, logs the utterance, and pushes the robot transcript to the screen provider.

`listen()` signals listening state on the device, calls `nlu_provider.listen()` in a worker thread, logs any transcript, and pushes user transcript to the screen provider. When no `timeout` is passed (i.e. the move has no `"timeout"` field) it uses `InteractionConfig.listen_timeout`. Providers must enforce that timeout on the service side too: `DialogflowNLUProvider` sends a `StopListeningMessage` when it expires and then waits up to `stop_grace_seconds` for Dialogflow's final result (Dialogflow keeps streaming until the stream is closed), so keep `DialogflowConf.timeout` at `None` or above the longest per-move timeout.

`listen()` also takes a `listen_type` (`"ask_yesno"`, `"ask_options"`, ...), the expected answers as `keywords={label: [phrases]}`, and the move's `listen_settings`. Settings resolve in `InteractionConfig.resolve_listen_settings()` (`src/nardial/listen_settings.py`): move, then `InteractionConfig.listen_settings[listen_type]`, then the agent-wide attribute, then `ListenSettings` defaults. With `keyword_shortcut` on, keywords given, and a provider with `supports_interim_results = True`, the provider's `listen()` gets an `on_interim(transcript, is_final)` callback. When a short interim transcript matches (`match_keywords()` in `providers/nlu/keywords.py`) and stays unchanged for `keyword_confirm_delay` seconds (or is final), the orchestrator calls `nlu_provider.cancel()` and returns `NLUResult(transcript, intent=<matched label>)` immediately. The provider call keeps running in the background; the next `listen()` first waits for it (up to `stop_grace_seconds`) and discards its result. `ask_yesno()` passes the yes/no synonyms for `InteractionConfig.language`, so the matched label is one of the `INTENT_YESNO_*` constants. When the provider returns text without an intent (Whisper), `ask_yesno()` finds the intent with `match_yesno()` in the same file, before the attempt is logged. This does not depend on `keyword_shortcut`; `ask_options()` passes the options and returns a matched option directly.

With `vad_endpointing` on and a `vad_provider` set, `_listen()` also calls `vad_provider.start(on_change)` for the duration of the listen (`_start_vad_endpointing()`). Once the user has spoken during this listen, a `False` (silence) starts a `vad_silence_delay` timer that a new `True` cancels. With an NLU provider that sends interim transcripts (`supports_interim_results`), the user counts as having spoken only after a non-empty transcript: the VAD alone also reacts to the robot's own voice and to noise, which would end the listen before the user said anything. If the VAD reported speech and then silence during this listen before that first transcript arrived (a short answer), the timer starts when the transcript arrives. With other NLU providers, a `True` from the VAD counts as speech. The transcript matters when the user answers right after the robot: the microphone also hears the robot, so the VAD can still be in its "speaking" state and never report a new start of speech; when it fires, the orchestrator calls `nlu_provider.cancel()`, which for Dialogflow returns the result for the audio so far. `ask_llm` listens use `listen_type="ask_llm"` and the move's listen settings.

`request_from_llm()` builds provider-agnostic `Message` objects, optionally adds retrieved snippets from the vector store when RAG is enabled, calls `llm_provider.complete()`, and optionally parses JSON output. It returns `None` when the request fails.

The texts for when the LLM gives no answer are defined in `llm_fallbacks.py`. `MiniDialog._choose_llm_fallback()` looks them up in the move or dialog first and then in `InteractionConfig`. In `_run_llm_exchange()` a fallback is a normal turn: it is spoken, logged with `fallback: true`, added to the history the LLM gets, and followed by a listen. After `MAX_LLM_FAILURES` failures in a row the exchange says `llm_failure_text` and ends.

`disconnect()` closes TTS, device, vector store, and screen resources.

**Logging.** Modules log with `logging.getLogger(__name__)`. `nardial/log.py` shows these messages in the terminal, and `InteractionConfig(log_level=...)` sets their level. Use `print` only where the output is the feature itself, such as `NullTTSProvider`. What participants said is logged at `INFO` level, so that researchers can check it in the terminal during a study.

## Providers

Providers are protocol-based adapters. Each provider role has a small required interface in `src/nardial/providers/<role>/__init__.py`, with concrete implementations beside it.

| Role | Protocol responsibility | Examples                                                                                |
| --- | --- |-----------------------------------------------------------------------------------------|
| Device | Hardware setup, microphone, audio playback, animations, LEDs, listening signals, disconnect | `DesktopAdapter`, `PepperAdapter`, `NaoAdapter`, `AlphaminiAdapter`, `ReachyMiniAdapter` |
| TTS | Convert text into speech/audio and play it on the configured device | `GoogleTTSProvider`, `ElevenLabsTTSProvider`, `LocalTTSProvider`, `NaoqiTTSProvider`, `NullTTSProvider` |
| NLU | Listen for user input and return `NLUResult(transcript, intent, confidence)` | `DialogflowNLUProvider`, `WrittenKeywordNLUProvider`                                    |
| LLM | Complete a list of chat-like `Message` objects under a system prompt | `SICLLMProvider`, `OpenAIGPTProvider`, `EchoLLMProvider`                                |
| Vector store | Ingest/query retrieval snippets for RAG | `RedisVectorStoreProvider`, `NullVectorStoreProvider`                                   |
| Screen | Display transcripts/media/HTML and collect browser input | `SICScreenAdapter`, `PepperTabletScreenAdapter`, `NullScreenProvider`                   |
| VAD (optional) | Report when the user starts and stops speaking, for `vad_endpointing` | `SICVoiceDetectionProvider` |

Providers should hide service-specific details. The rest of the runtime should only rely on the protocol methods.

**Device adapters that can stream and stop audio** set `supports_audio_streaming = True` and have two more methods. They are not in the `DeviceAdapter` protocol, so adapters without them keep working. Check the flag with `getattr(device, "supports_audio_streaming", False)` before you use them. `DesktopAdapter`, `ReachyMiniAdapter` and `NaoAdapter` get them from `SICAudioStreaming` (`providers/device/sic_audio.py`). Another adapter can extend it too, when its speakers in SIC accept `AudioChunkMessage` and `StopAudioMessage`.

- `play_audio_stream(chunks, sample_rate)` plays an iterable of 16-bit mono audio while it is still arriving. It returns when the sound has ended or was stopped. After a stop it returns at the next chunk, so `chunks` must not wait forever. `LocalTTSProvider` uses it, through `Playback.play_stream()`.
- `stop_audio()` stops all audio of the device and does not wait. SIC handles requests and messages on separate threads, so a stop can arrive before the audio of `play_audio_bytes`, which then still plays. Repeat the stop until `play_audio_bytes` has returned. `Playback` does this for you.

**Audio that can be stopped** is played with `Playback` (`providers/device/playback.py`). The TTS providers and `InteractionOrchestrator.play_audio_async()` use it.

- `play_stream(chunks, sample_rate)` does the same as `play()`, for audio that is still arriving. Only use it on a device with `supports_audio_streaming`. After a `cancel()`, the caller must also end `chunks`.
- `play()` blocks, so call it in a worker thread. `cancel()` can be called from any thread and does not wait.
- `cancel()` calls `stop_audio()` only on a device with `supports_audio_streaming`, and only while this playback is playing. It repeats the stop until playback has returned. A lock makes sure that a cancel just before playback is not missed, and that a late stop does not end the next audio. On other devices the piece of audio that is playing finishes.
- Start the next playback only after `play()` has returned. `play_audio_async()` therefore waits for the silence after a pause.
- On a device that cannot stop audio, `play_audio_async()` lets the file finish and then waits for resume. It does not play the file again.

**TTS providers with a SIC speech service** extend `SICTTSProvider` (`providers/tts/sic_tts.py`). It handles what they have in common:

- `speak()` runs in a worker thread that a pause cannot stop. Each call therefore has its own `Playback`, which `cancel()` cancels. This is checked before each request and before each playback.
- A lock around the whole `speak()` makes a new sentence wait until the cancelled one has ended.
- A failed request (`SICFailureMessage`, `TimeoutError` or no audio) is logged and ends `speak()` without an exception. Nothing is cached.
- The cache holds the original audio. It is amplified when it is played. Raise `CACHE_KEY_VERSION` when older cached audio must not be used anymore.
- `_say_chunk()` looks in the cache, and calls `_say_new()` for audio that is not there. Override `_say_new()` to play audio while it arrives.

**`LocalTTSProvider`** (`providers/tts/local.py`) uses the `TTS` service of SIC. It overrides `_say_new()`:

- `request()` of the connector only returns when all audio has been made. So it runs on its own thread, and `speak()` plays the pieces that the callback puts in a queue. `_SpeechStream` holds all of this for one request.
- It asks for pieces on every device, because the time limit counts for each piece. `request()` itself has a limit of 180 seconds.
- On a device that cannot stream, and for amplified speech, it plays the audio of the reply. It never plays audio with an error there.
- Only the audio of a reply without `error` and `stopped` goes into the cache. The pieces do not prove that the audio is complete, because a stream also ends with a last piece after an error.
- `cancel()` stops the device, puts an end marker in the queue, and sends `StopAudioMessage(stream_id)` to the service. The service remembers the ID, so this also works when the stop arrives before the request.
- The cache key has a hash of the recording and its words, and not the name of the voice.

## Screen Assets

`run-webserver` runs in its own process and only knows what is in the `WebserverConf` it receives. `screen_webserver_conf(assets_root=...)` (`providers/screen/webserver.py`) stores the assets folder in that conf and adds `AssetsExtension` to its `extensions`. SIC loads the extension in the webserver process, where it serves the folder at `/assets/<path>`. `SICScreenAdapter` turns `assets/...` in a dialog into `/assets/...`.

## Screen Input and EventBus

The screen system uses `EventBus` for web input.

For `wait_for_web_input`:

1. The move handler shows buttons through `screen_provider.show_buttons(options)`.
2. It subscribes to the session bus with a predicate matching `Event.type == "web_input"` and `data["value"] in options`.
3. The screen provider emits web input events when the browser UI is clicked or submitted.
4. The move waits until an event arrives or the timeout expires.
5. It hides input and resolves the move outcome.

The event bus also supports queued session-level events with interrupt levels, but the currently active runtime path mainly uses move-level subscriptions for web input.

## Conversation State

`ConversationState` tracks continuity and transcripts.

It stores:

- sessions and their events
- ordered dialog IDs per session
- completed dialog IDs across sessions
- persistent user model data
- topics of interest

Participant transcripts are written under `participants/<participant_id>.json` in the current working directory by default. When a `participant_id` is provided, continuity is restored through `UserModel` and saved back at the end of the session.

Without a datastore (`UserModel.has_datastore` is false), `restore_participant_state()` reads the completed dialogs, topics and last saved variables from the completed sessions in that file instead. With `persist_state=False` nothing is restored from the file.

`keep_out_of_git()` (`src/nardial/private_folder.py`) puts a `.gitignore` in `participants/`, `logs/` and the speech cache. Call it for every new folder that can hold participant data.

With `persist_state=False` nothing is written to `participants/` and `UserModel` does not use SIC's Redis datastore component; with `use_redis_datastore=False` only the latter. Neither affects SIC's Redis pub/sub connection. `UserModel` connects with `DB_IP`, `DB_PORT` and `DB_PASS` (see `redis_settings.py`), like SIC itself. It tries to connect to the datastore once per process: after a failure, `user_model._datastore_failed` keeps later sessions from waiting for the timeout again. With `require_redis_datastore=True` it always tries, and raises a `RuntimeError` if connecting, reading or a first write fails.

SIC's datastore component sends no reply when Redis reports an error, so `UserModel` notices a failed request by its timeout (`_REQUEST_TIMEOUT`). After a failure it logs a warning, reads only from its cache until a write succeeds, and sends the values in `_unsaved` again with every next write. If the first read failed, `save_continuity()` adds to the stored completed dialogs and topics instead of overwriting them.

The transcript is also the session log, saved after every event. `SessionManager.run_async()` passes dialogs a `SessionHistory` (`session_log.py`), a `list` whose `append()` adds a `timestamp` and calls `ConversationState.record_event()`, which appends the event to the session and saves the file. Dialogs record moves through `MiniDialog._record_robot()` / `_record_question()` / `_record_answer()` / `_record_system()`. `_record_question()` and `_record_answer()` go through `_record_robot()` and `_record_user()`, the recording methods of earlier versions, which are kept so custom dialog types and code that wraps them keep working: `_record_robot()` logs an `ask_*` text as `question`, and `_record_user()` logs its text as `text` (without NLU data when called directly; `_record_answer()` passes what the NLU heard). `_record_answer()` takes the NLU data from `ConversationAgent.last_nlu_result` and `last_attempts` (filled by `_listen_attempt()` on every listen in `ask_yesno` / `ask_open` / `ask_options`). Robot speech events get the `character` of the move being executed (`MiniDialog._move_stack`, kept by `_dispatch_move()`). `SessionManager.run_async()` also logs `control` events (through `SessionControl.add_listener()`), and a `session_end` event with `completed` and `reason` (`_stop_reason()` for a stop or crash). The SIC framework installs its own Ctrl+C handler that ends the process with `os._exit()`, so no exception reaches the session: `SessionManager.run()` puts its own SIGINT/SIGTERM handler in front of it (`_install_stop_handlers()`), which logs `session_end` and then calls the previous handler. SIC's shutdown can hang (seen while stopping the desktop microphone) and SIC ignores further Ctrl+C presses while shutting down, so the handler also starts a timer that ends the process with `os._exit(1)` after `STOP_GRACE_SECONDS`, and a second Ctrl+C ends it at once. Ctrl+Break (`SIGBREAK`, Windows) is handled the same way. `_atomic_write_json()` uses a separate temporary file per write, so that save cannot get mixed with one it interrupted. See the README's "Session log" section for the format.

`count_completed_sessions()`, `truncate_from_session(n)`, and `find_incomplete_session()` all read that persisted transcript directly (via `_load_participant_transcript()`) rather than the in-memory `sessions` list, since a fresh `ConversationState` instance's `sessions` list starts empty and is never repopulated from disk on init. `truncate_from_session(n)` keeps the sessions before the first one with session number `n` or higher (see "Returning participants"). `find_incomplete_session()` returns the participant's last persisted session when it did not complete (`session_completed()`: no `session_end` event with `completed: true`; sessions from earlier versions count as completed when they have `ended_at`); `SessionManager(resume=True)` uses it to decide whether to resume. `end_session()` adds a completed `session_end` when the caller did not log one.

**Turn-taking times.** `turn_log.py` collects the times of each listen (`ListenTiming`) and each time the robot speaks (`SpeechTiming`). `InteractionOrchestrator` passes them as an event to `on_turn_event`, which `SessionManager` sets to add them to the session log. They are saved together with the next event (`record_event(save=False)`): writing the file takes time, and would delay listening right after the robot has spoken. They have no `text` field, because LLM follow-ups use every logged `text` as conversation context. A device adapter calls `audio_started()` just before it plays audio, or for a stream when the speakers report that it started. That report arrives on another thread, so `SICAudioStreaming` runs it in the context of the caller. An NLU provider can set `NLUResult.timed_out`; without it, a listen without a transcript that took the whole timeout counts as timed out.

**Resuming on the agenda.** Slot progress (run count and start time per agenda item) lives only inside the resolver, so a resumed session used to start the agenda from the top: fixed dialogs that already ran were skipped, but every slot ran again with its full count and time (e.g. a chitchat slot before a math slot ran again after a stop during maths). `iter_agenda_steps()` (`agenda/resolver.py`) yields an `AgendaStep(agenda_index, dialog, inserted_by)` per dialog, and `_run_dialogs()` logs `agenda_index` on every `dialog_start` (`iter_agenda()` yields just `(agenda_index, dialog)` pairs). On resume, `SessionManager._resume_position()` reads the stopped session's events (`_resume_events`): it continues at the item of the last `dialog_start`, with a `SlotProgress` for it (dialogs finished there, from `_finished_per_agenda_item()`, and seconds spent there from `_seconds_in_agenda_item()`, which sums each run's time in the item up to the next item's `dialog_start` or `session_end`). `iter_agenda_steps(start_index, progress)` skips the items before it, treats an item without bounds as done only if its dialog finished, and lets a slot continue only if `_should_repeat()` still allows it, with its timer started `elapsed` seconds in the past. Sessions without `agenda_index` (logged by earlier versions) continue after the last `DialogRef` whose id already ran. Dialogs that were interrupted (`_interrupted_dialog_ids()`: last `dialog_start` without a `dialog_end`) are left out of `_resume_completed_ids`, so they stay eligible and can run again. A `session_resume` event records where it continued. `resolve_agenda()` is unchanged for callers: it wraps `iter_agenda_steps()`.

Periodic inserts continue on resume too. Their `dialog_start` has an `inserted_by` field (`"slot"` for a slot's own `periodic` option, `"agenda:<n>"` for the n-th agenda-wide insert), so `_finished_per_agenda_item()` does not count them as slot dialogs. `_insert_progress()` replays the events into an `InsertProgress` per insert (time and dialogs counted since the period started, inserts done, leaving out the time the session was stopped), from which `InsertState` continues: `min_inserts`/`max_inserts` hold for the whole session. An insert that was interrupted runs again.

`save_participant_transcript()` keeps the sessions already on disk and replaces only those with the same `session_id` as an in-memory session; `truncate_from_session()` passes `keep_persisted=False` because it writes exactly the sessions it kept. `start_session()` numbers a new session after the persisted ones, so a new process gets `sess_0002` rather than reusing `sess_0001`. The in-memory `sessions` list itself still starts empty on init (see [issue #166](https://github.com/Social-AI-VU/nardial/issues/166)).

**Returning participants.** A session ID (`sess_0003`) is unique in the participant file. The session number is saved apart from it, as `metadata["session_number"]`, because a repeated session has the same number as the one before it. `start_session()` uses the number after the last session by default, `SessionManager.start_session()` passes another one for `repeat_session` and `session_index`. Sessions from earlier versions have no saved number and count by their position in the file (`saved_session_number()`). Without a `participant_id`, every run is session 1.

`start_over()` and `truncate_from_session(n)` share `_reset_to(retained)`, which works in this order: copy the sessions and stored variables to `participants/backups/` (`_back_up_participant()`), replace the values in the datastore (`UserModel.replace_all()`), write the participant file. `replace_all()` deletes every key that is not in the new values, and reads the record again to check it. Each step raises when it fails, so a session never starts with a part of the old memory. Other `UserModel` methods only log a warning. `start_over()` also raises when a datastore is expected but not available; `truncate_from_session()` only warns then.

`EligibilityRule.explain()` gives the reason that is logged when a dialog is skipped (`ineligibility_reasons()`). Override it in a custom rule for a clearer message than the name of the rule.

## Adding a New Move Type

To add a new JSON move:

1. Add a move type constant and optional typed move class in `moves.py`.
2. Add the type to `ALLOWED_MOVE_TYPES` in `authoring/factory.py`.
3. Extend `MoveFactory.validate()` with required fields.
4. Add a branch in `MiniDialog._dispatch_move()`.
5. Implement `MiniDialog.handle_move_<name>()`.
6. Update README/docs and add tests in `tests/`.

If the move talks to hardware or a service, prefer going through `ConversationAgent` or `InteractionOrchestrator` rather than importing a concrete provider.

## Adding a New Dialog Type

Subclass the closest existing dialog class and register it under a new JSON `type` string with `@register_dialog_type` (`dialog_types.py`):

```python
from nardial.dialog_types import register_dialog_type
from nardial.mini_dialogs import ChitchatDialog

@register_dialog_type("evening_chitchat")
class EveningChitchat(ChitchatDialog):
    DEFAULT_ELIGIBILITY = ChitchatDialog.DEFAULT_ELIGIBILITY + [MyEveningRule()]
```

The class must be imported (so the decorator runs) before dialog JSON is loaded. A subclass inherits:

- its parent's `validate_doc()` / `from_doc()` / `to_doc()`, so JSON with `"type": "evening_chitchat"` accepts the same fields as `chitchat`. Override them, calling `super()`, to add fields of your own;
- its parent's `DIALOG_TYPE` and `INDEX_ATTRS`, so agenda slots that select by `DIALOG_TYPE` (e.g. `ChitchatSlot`) still pick it up. `TYPE_NAME` (the JSON string) is separate from `DIALOG_TYPE` (the built-in category).

Override `DEFAULT_ELIGIBILITY` to add or drop rules (see "Dialog Eligibility"). Rule instances are shared by every dialog of the class, so keep them stateless. Registering a different class under a name that's already taken raises `ValueError`.

### From JSON

When a type only changes eligibility rules, authors can define it without Python, using a `define_type` document (schema in the README's "Custom dialog types"). `DialogTypeFactory` (`authoring/factory.py`) validates the definition and builds it with `type()`. The result is a subclass of `extends`, with `DEFAULT_ELIGIBILITY` set to the parent's rules minus `remove_rules` (matched by `RULE_NAME`) plus the rules built from `add_rules`. It is registered under the `define_type` name. The original doc is kept as `TYPE_DEFINITION`. Loading an identical definition again returns the existing class, so loading a types file again is safe. A different definition under a taken name, including a built-in type name, raises `ValueError`.

`DialogTypeFactory.validate_doc()` reports each of these as an error:
- unknown keys;
- an unknown `extends`;
- an unknown rule name, or bad rule settings, in `add_rules`;
- a `remove_rules` name that isn't one of the base type's rules.

## Adding a New Provider

To add a provider:

1. Read the role protocol in `src/nardial/providers/<role>/__init__.py`.
2. Implement the required methods in a new module under that provider package.
3. Keep credentials and service-specific configuration in the provider constructor.
4. Return protocol-level types such as `NLUResult` or `Message`.
5. Make cancellation/cleanup safe where relevant (`cancel()`, `close()`).
6. For the times in the session log: call `audio_started()` (`turn_log.py`) in a device adapter just before it plays audio, and set `NLUResult.timed_out` in an NLU provider that knows it.
7. Add tests using a local/null implementation pattern where possible.

Provider implementations should be swappable. A session should not need different dialog JSON when switching from desktop to Pepper, from Google TTS to ElevenLabs, or from terminal NLU to Dialogflow.

## Common Extension Points

- Change dialog authoring schema: `authoring/factory.py` (shared fields), each dialog class's `validate_doc()`/`from_doc()`/`to_doc()` (type-specific fields)
- Add dialog types: `dialog_types.py`, `mini_dialogs.py`
- Change move runtime behavior: `mini_dialogs.py`
- Add functions for dialog `prerequisites`: `@MiniDialog.register(name)` (`mini_dialogs.py`)
- Change or add eligibility rules: `eligibility.py` (`register_rule`)
- Change agenda item types, resolution, or session plans: `agenda/*.py`
- Change persistence and continuity: `conversation_state.py`, `user_model.py`
- Change speech/listening/LLM orchestration: `conversation_agent.py`, `interaction_orchestrator.py`
- Add hardware/service integrations: `providers/**`
- Add screen behavior: `providers/screen/**`, `events/**`, `providers/screen/web/static/screen.js`
