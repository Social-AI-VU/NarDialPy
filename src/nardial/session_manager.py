import json
import os
import signal
import threading
from datetime import datetime

import numpy as np
import asyncio
import logging

from nardial.agenda.items import AgendaContext, DialogRef, coerce_agenda_item
from nardial.agenda.periodic import InsertProgress, PeriodicInsert
from nardial.agenda.resolver import (  # noqa: F401 (resolve_agenda re-exported)
    INSERTED_BY_SLOT, SlotProgress, inserted_by_agenda, iter_agenda_steps, resolve_agenda,
)
from nardial.agenda.session_plan import load_session_plan
from nardial.controls import SessionControl
from nardial.conversation_agent import ConversationAgent
from nardial.conversation_state import ConversationState
from nardial.dialog_registry import DialogRegistry
from nardial.eligibility import ineligibility_reasons, is_dialog_eligible
from nardial.session_log import TIMESTAMP_FORMAT, SessionHistory
from nardial.turn_log import TURN_EVENT_TYPES

from nardial.authoring import load_dialog_registry, load_dialog_types
from nardial.events import EventBus

logger = logging.getLogger(__name__)

# What SessionManager(returning_participant=...) accepts.
RETURNING_PARTICIPANT_CHOICES = ("continue", "repeat_session", "start_over")


class SessionManager:
    """
    Orchestrates a full conversational session by selecting, running,
    and logging dialogs according to a session agenda and conversation state.
    """

    def __init__(self, session_agenda: list, agent: ConversationAgent, dialog_json_path: str, participant_id=None,
                 session_plan_path=None, session_index=None, reset_history_from_session=None, resume: bool = False,
                 dialog_types_path=None, inserts=None, persist_state: bool = True, print_session_history: bool = True,
                 use_redis_datastore: bool = True, require_redis_datastore: bool = False,
                 returning_participant: str = "continue"):
        """
        Initialize a session manager.

        :param session_agenda: Ordered list of dialog IDs and/or agenda item
            dicts/AgendaItem instances to resolve via `resolve_agenda()`. An
            empty list runs every loaded dialog, in loaded order.
        :param agent: ConversationAgent responsible for interaction (speech, LLM, etc.).
        :param dialog_json_path: Path to JSON file or directory containing dialog definitions.
        :param participant_id: Optional identifier for the user/participant.
        :param session_plan_path: Optional path to a `SessionPlan` JSON file. When
            set, the template picked for this participant's current session number
            overrides `session_agenda`; falls back to `session_agenda` unchanged if
            the plan fails to load or defines no templates.
        :param session_index: Overrides the auto-detected session number used to pick a
            `SessionPlan` template and exposed to eligibility rules as
            `AgendaContext.session_index`. To do the last session again, use
            `returning_participant="repeat_session"`.
        :param reset_history_from_session: When set, removes this participant's sessions from this
            1-based session number onward before the new session starts. The finished dialogs,
            topics and variables go back to the end of the last session that is kept. The old
            data is first copied to `participants/backups/`.
        :param resume: When True, checks for an incomplete session (one without a completed
            `session_end` event, e.g. left behind by Ctrl+C or a crash) and resumes it by reusing its
            session id and skipping the dialogs it already ran. Proceeds as a fresh
            session when no incomplete session is found.
        :param dialog_types_path: Optional path to a JSON file or directory of custom
            dialog type definitions (`define_type` docs). Loaded before the dialogs in
            `dialog_json_path`, which may then use these types.
        :param inserts: Optional list of agenda-wide periodic inserts
            (`PeriodicInsert` instances or their dict form), e.g. one of a set
            of selected dialogs every 2 minutes across all agenda items. A session plan template
            with its own `inserts` overrides this list.
        :param persist_state: When False, the session log, user model and completed dialogs are only
            kept in memory: nothing is written to `participants/` or to the Redis datastore. The
            session can then not be resumed, and a next session does not know about it.
        :param print_session_history: When False, the session history and topics of interest are not
            printed at the end of the session.
        :param use_redis_datastore: When False, the user model is kept in memory without trying to
            connect to SIC's Redis datastore component. The session log is still written to
            `participants/`, and SIC's Redis pub/sub connection is not affected.
        :param require_redis_datastore: When True, raise a RuntimeError here if the user model cannot be
            read from or saved to the Redis datastore, instead of continuing in memory. Needs a
            `participant_id`. A failure later in the session only logs a warning.
        :param returning_participant: What happens when this participant did a session before.
            `"continue"` (default): the next session, with everything that is remembered.
            `"repeat_session"`: the same session number again, with everything that is remembered.
            Dialogs that are done are skipped if their rules say so.
            `"start_over"`: session 1 again, and everything that was stored about this participant
            is removed. The old data is first copied to `participants/backups/`. Raises a
            RuntimeError when the old data cannot be copied or removed.
        """
        self._check_returning_participant(returning_participant, {
            "resume": resume,
            "reset_history_from_session": reset_history_from_session is not None,
            "session_index": session_index is not None,
        }, participant_id, persist_state)
        if reset_history_from_session is not None and not persist_state:
            raise ValueError("reset_history_from_session changes the saved history, "
                             "so it cannot be combined with persist_state=False")
        self.session_agenda = session_agenda
        self.inserts = [PeriodicInsert.coerce(insert) for insert in (inserts or [])]
        self.dialog_types_path = dialog_types_path
        if dialog_types_path:
            self.load_dialog_types_from_json(dialog_types_path)
        self.registry = self.load_dialog_registry_from_json(dialog_json_path)
        self.agent = agent

        self.session_plan_path = session_plan_path
        self.session_index = session_index
        self.reset_history_from_session = reset_history_from_session
        self.resume = resume
        self.returning_participant = returning_participant
        self.print_session_history = print_session_history
        # Dialog ids already run in an incomplete session being resumed; kept
        # separate from conversation_state.completed_dialogs (see
        # _build_agenda_context()) so a crash-free session behaves identically
        # to before this attribute existed.
        self._resume_completed_ids: set = set()
        # Events the incomplete session logged before it was stopped; used to find where on the
        # agenda to continue (see _resume_position()).
        self._resume_events: list = []

        self.conversation_state = ConversationState(participant_id=participant_id, persist_state=persist_state,
                                                    use_redis_datastore=use_redis_datastore,
                                                    require_redis_datastore=require_redis_datastore)

        earlier_sessions = self.conversation_state.count_sessions()
        if self.returning_participant == "start_over":
            self.conversation_state.start_over()
        if self.reset_history_from_session is not None:
            logger.warning(f"Resetting history for participant_id={participant_id!r} "
                           f"from session {self.reset_history_from_session} onward.")
            self.conversation_state.truncate_from_session(self.reset_history_from_session)
            earlier_sessions = self.conversation_state.count_sessions()

        if self.resume:
            incomplete = self.conversation_state.find_incomplete_session()
            if incomplete is not None:
                # find_incomplete_session() reads it from the persisted
                # transcript, not from conversation_state.sessions (which is
                # empty on a fresh instance) -- register it in-memory too, or
                # every later add_dialog_id()/add_events()/end_session() call
                # for this session_id raises KeyError.
                self.conversation_state.sessions.append(incomplete)
                self.session_id = incomplete.session_id
                self._resume_events = list(incomplete.events or [])
                # A dialog that was interrupted (started, never ended) is not done: it may run again.
                interrupted = self._interrupted_dialog_ids(self._resume_events)
                self._resume_completed_ids = set(incomplete.dialog_ids or []) - interrupted
                if interrupted:
                    logger.info(f"Interrupted dialog(s) that may run again: {sorted(interrupted)}")
                logger.info(f"Resuming incomplete session_id={self.session_id}; "
                            f"{len(self._resume_completed_ids)} dialog(s) already completed: "
                            f"{sorted(self._resume_completed_ids)}")
            else:
                logger.info("resume=True but no incomplete session was found; starting a fresh session.")
                self.session_id = self.start_session()
        else:
            self.session_id = self.start_session()

        if self.session_plan_path:
            template = self._resolve_session_plan_template()
            if template is not None:
                self.session_agenda = template.agenda
                if template.inserts is not None:
                    self.inserts = [PeriodicInsert.coerce(insert) for insert in template.inserts]

        self._bus = None
        if participant_id is not None:
            self._announce_participant(earlier_sessions)

    @staticmethod
    def _check_returning_participant(choice, other_options, participant_id, persist_state):
        """Raise a ValueError when `returning_participant` is unknown or does not fit the other options."""
        if choice not in RETURNING_PARTICIPANT_CHOICES:
            raise ValueError(f"returning_participant must be one of {', '.join(RETURNING_PARTICIPANT_CHOICES)}, "
                             f"not {choice!r}")
        if choice == "continue":
            return
        used = [name for name, is_used in other_options.items() if is_used]
        if used:
            raise ValueError(f"returning_participant={choice!r} cannot be combined with {', '.join(used)}")
        if participant_id is None:
            raise ValueError(f"returning_participant={choice!r} needs a participant_id")
        if choice == "start_over" and not persist_state:
            raise ValueError("returning_participant='start_over' changes the saved data, "
                             "so it cannot be combined with persist_state=False")

    def _announce_participant(self, earlier_sessions: int) -> None:
        """Log which session this is for the participant and why, and which dialogs are already done."""
        participant = f"Participant {self.conversation_state.participant_id!r}"
        number = self._session_number()
        if self._resume_events or self._resume_completed_ids:
            logger.info(f"{participant} continues interrupted session {number}.")
        elif not earlier_sessions:
            logger.info(f"{participant} has no earlier sessions. This is session {number}.")
        elif self.returning_participant == "start_over":
            logger.info(f"{participant} starts over, without the {earlier_sessions} earlier session(s). "
                        f"This is session {number}.")
        else:
            logger.info(f"{participant} returns, with {earlier_sessions} earlier session(s). "
                        f"returning_participant={self.returning_participant!r}. This is session {number}.")

        context = self._build_agenda_context()
        done = set(context.completed_ids)
        skipped = [dialog_id for dialog_id, dialog in self.registry.by_id.items()
                   if dialog_id in done and not is_dialog_eligible(dialog, context)]
        if skipped:
            logger.info(f"Minidialogs that are already done and will be skipped: {', '.join(skipped)}")

    @staticmethod
    def load_dialog_types_from_json(path):
        """
        Register the custom dialog types defined in a JSON file or directory.

        Errors are logged; types that loaded successfully stay registered.

        :param path: Path to the dialog types JSON file or directory.
        :return: List of registered dialog type classes.
        """
        types, errors = load_dialog_types(path)
        if errors:
            logger.error(f"Failed to fully load dialog types: {errors}")
        logger.info(f"Loaded {len(types)} dialog types from {path}")
        return types

    @staticmethod
    def load_dialog_registry_from_json(path):
        """
        Load a DialogRegistry from a JSON file or directory using the authoring loader.

        Per-file/per-doc errors are logged but never discard dialogs that
        loaded successfully (unlike the old all-or-nothing `load_dialogs()`
        wrapper this replaces).

        :param path: Path to the dialog JSON file or directory.
        :return: DialogRegistry (possibly partially populated if some files/docs failed).
        """
        try:
            registry, errors = load_dialog_registry(path)
            if errors:
                logger.error(f"Failed to fully load dialogs: {errors}")
            logger.info(f"Loaded {len(registry.by_id)} dialogs from {path}")
            return registry
        except Exception as e:
            logger.error(f"Failed to load dialogs: {e}")
            return DialogRegistry()

    def start_session(self):
        """
        Initialize a new session in the conversation state.

        Generates or retrieves a run ID, registers the session, and logs it.

        :return: The created session ID.
        """
        run_id = os.environ.get("RUN_ID") or f"run_{np.random.randint(1_000_000):06d}"
        participant_id = self.conversation_state.participant_id
        session_number = self.session_index
        if self.returning_participant == "repeat_session":
            session_number = self.conversation_state.last_session_number(participant_id) or 1
        session_id = self.conversation_state.start_session(
            participant_id=participant_id,
            run_id=run_id,
            session_number=session_number  # None: the number after the last session
        )
        logger.info(f"Started session_id={session_id} run_id={run_id}")
        return session_id

    def _current_session_number(self) -> int:
        """1-indexed number of the session that was just started, counting the sessions of earlier runs."""
        return self.conversation_state.current_session_number()

    def _session_number(self) -> int:
        """Session number used for plan templates and session-based eligibility rules.

        `session_index`, when set, overrides the auto-detected number.
        """
        return self.session_index if self.session_index is not None else self._current_session_number()

    def _resolve_session_plan_agenda(self):
        """This session's agenda from `session_plan_path`, or `None` (see `_resolve_session_plan_template`)."""
        template = self._resolve_session_plan_template()
        return template.agenda if template is not None else None

    def _resolve_session_plan_template(self):
        """Pick this session's `SessionTemplate` from `session_plan_path`, if set.

        Returns `None` (leaving `session_agenda` as given) when no plan path
        was set, the plan fails to load, or it defines no templates at all.
        `session_index`, when set, overrides the auto-detected session number.
        """
        plan, errors = load_session_plan(self.session_plan_path)
        if errors:
            logger.error(f"Problems loading session plan {self.session_plan_path}: {errors}")
        if plan is None:
            return None

        session_number = self._session_number()
        template = plan.get_template(session_number)
        if template is None:
            logger.warning(f"Session plan {plan.plan_id!r} has no templates; keeping the given session_agenda.")
            return None

        logger.info(f"Session plan {plan.plan_id!r}: using template for "
                    f"session_index={template.session_index} (session_number={session_number})")
        return template

    def _build_agenda_context(self) -> AgendaContext:
        """Assemble the AgendaContext resolve_agenda() resolves this session's agenda against.

        `completed_ids` and `topics_of_interest` are the same mutable objects
        `conversation_state` and dialog moves already read/write, so
        `context.mark_completed()` and in-dialog interest tracking stay in
        sync with the rest of session bookkeeping without any extra copying.

        When resuming an incomplete session, dialogs already run before the
        crash (`_resume_completed_ids`) are folded into `completed_ids` as a
        fresh list -- not by mutating `conversation_state.completed_dialogs`
        itself -- so the normal `ExcludeIfSeenRule` machinery treats them as
        already done, same as it would for a prior session's completions.
        They're also exposed via `session_completed_ids` directly. A
        crash-free session (`_resume_completed_ids` empty) is unaffected:
        `completed_ids` stays the same object as before.
        """
        completed_ids = self.conversation_state.completed_dialogs
        if self._resume_completed_ids:
            completed_ids = list(completed_ids) + [
                dialog_id for dialog_id in self._resume_completed_ids if dialog_id not in completed_ids
            ]
        return AgendaContext(
            registry=self.registry,
            completed_ids=completed_ids,
            session_completed_ids=list(self._resume_completed_ids),
            user_model=self.conversation_state.user_model,
            topics_of_interest=self.conversation_state.topics_of_interest,
            session_index=self._session_number(),
        )

    def run(self):
        """Run the session synchronously and ensure a graceful shutdown.

        This wraps asyncio.run(self.run_async()) and guarantees that the
        agent's orchestrator is disconnected (providers closed) even if
        the session raises an exception.
        """
        restore_stop_handlers = self._install_stop_handlers()
        try:
            asyncio.run(self.run_async())
        finally:
            restore_stop_handlers()
            # Attempt best-effort graceful shutdown of provider resources.
            try:
                if hasattr(self.agent, "orchestrator") and self.agent.orchestrator is not None:
                    try:
                        # Stop any logging thread first (if used)
                        if hasattr(self.agent.orchestrator, "stop_logging"):
                            try:
                                self.agent.orchestrator.stop_logging()
                            except Exception:
                                pass
                        # Disconnect providers (TTS, device, vector store, screen)
                        if hasattr(self.agent.orchestrator, "disconnect"):
                            self.agent.orchestrator.disconnect()
                    except Exception:
                        # Swallow errors during shutdown but log for debug
                        logger.warning("Error while disconnecting orchestrator", exc_info=True)
            except Exception:
                pass

    async def run_async(self):
        """
        Execute the session by running each dialog in sequence.

        Handles:
        - Eligibility checks via EligibilityPolicy
        - Session history tracking
        - Updating conversation state (completed dialogs, topics, user model)
        - Persisting session results
        """

        self._bus = EventBus()
        # set_loop must happen before any source task starts so that emit_sync()
        # calls from callback threads (e.g. robot SDK) have a valid loop reference.
        self._bus.set_loop(asyncio.get_running_loop())
        sp = self.agent.orchestrator.screen_provider
        if sp is not None and hasattr(sp, "set_event_bus"):
            sp.set_event_bus(self._bus)
        # Pause/skip controls (InteractionConfig.controls) listen on the session bus.
        control = getattr(self.agent.orchestrator, "control", None)
        if not isinstance(control, SessionControl):
            control = None
        if control is not None:
            await self.agent.orchestrator.start_controls(self._bus)

        # An empty agenda runs every loaded dialog, in loaded order (same
        # fallback build_session_block() used to provide).
        agenda = self.session_agenda if self.session_agenda else list(self.registry.by_id.keys())
        if not self.session_agenda:
            logger.info("Session agenda is empty, running all dialogs.")

        # Every event is timestamped and saved to participants/<id>.json as it happens,
        # so the log is complete up to the moment the interaction is stopped.
        session_history = SessionHistory(
            # Turn-taking events are saved together with the next event: saving takes time, which would
            # delay listening right after the robot has spoken.
            on_append=lambda event: self.conversation_state.record_event(
                self.session_id, event, save=event.get("type") not in TURN_EVENT_TYPES)
        )
        self._session_history = session_history
        self._session_end_logged = False

        # Pause, resume and skip_listen are logged when they are used.
        def on_control(action):
            session_history.append({"role": "system", "type": "control", "action": action})

        if control is not None:
            control.add_listener(on_control)
            if control.paused:
                session_history.append({"role": "system", "type": "control", "action": "pause",
                                        "start_paused": True})
        self.agent.orchestrator.on_turn_event = self._log_turn_event
        try:
            await self._run_dialogs(agenda, session_history, control)
        except BaseException as e:
            # Stopped (Ctrl+C) or crashed: log why. Not completed, so resume=True can continue it.
            self._log_session_end(completed=False, reason=self._stop_reason(e))
            raise
        finally:
            self.agent.orchestrator.on_turn_event = None
            if control is not None:
                control.remove_listener(on_control)

        if control is not None:
            await self.agent.orchestrator.stop_controls()

        if self.print_session_history:
            print(json.dumps(session_history, indent=2))
            print("Topics of interest:", self.conversation_state.topics_of_interest)

        # Condense topics_of_interest into single-word keywords
        topics_of_interest = await self.condense_topics(self.conversation_state.topics_of_interest)

        self._log_session_end(completed=True, reason="completed")
        self.conversation_state.end_session(
            self.session_id,
            completed_ids=self.conversation_state.completed_dialogs,
            user_model=self.conversation_state.user_model,
            topics_of_interest=topics_of_interest
        )
        self.conversation_state.save()

    async def _run_dialogs(self, agenda, session_history, control):
        """Run the agenda's dialogs in order, recording their start and end in ``session_history``."""
        context = self._build_agenda_context()
        start_index, progress = self._resume_position(agenda)
        if self._resume_events or self._resume_completed_ids:
            resume_event = {"role": "system", "type": "session_resume", "agenda_index": start_index}
            if start_index in progress:
                resume_event["slot_dialogs"] = progress[start_index].count
                resume_event["slot_seconds"] = round(progress[start_index].elapsed)
            session_history.append(resume_event)
            logger.info(f"Resuming at agenda item {start_index}"
                        + (f" ({progress[start_index].count} dialog(s), {progress[start_index].elapsed:.0f}s already done)"
                           if start_index in progress else ""))
        # Without a position to continue from, the agenda starts over and so do its inserts.
        insert_progress = self._agenda_insert_progress() if start_index in progress else {}
        for step in iter_agenda_steps(agenda, context, inserts=self.inserts, start_index=start_index,
                                      progress=progress, insert_progress=insert_progress,
                                      after_insert=bool(progress) and self._stopped_after_insert()):
            agenda_index, dialog = step.agenda_index, step.dialog
            if control is not None:
                await control.wait_until_running()

            # Final safety-net gate: resolve_agenda() already checks eligibility
            # for slot-based agenda items, but a plain dialog id (DialogRef)
            # resolves regardless of eligibility, so this still guards every
            # existing list[str] agenda. The explicit _resume_completed_ids
            # check additionally catches a resumed session's already-run
            # dialogs even when the dialog type's own DEFAULT_ELIGIBILITY has
            # no ExcludeIfSeenRule at all (e.g. FunctionalDialog). It must not
            # check context.session_completed_ids: this loop appends to that
            # list via mark_completed(), so doing so would stop any dialog
            # (e.g. a functional dialog inserted periodically) from running twice in one
            # session. Outside of a resume, _resume_completed_ids is empty.
            # Periodic inserts skip this gate: their eligibility (with the
            # insert's own policy, if any) was just checked, and one that ran
            # before the stop may run again.
            if step.inserted_by is None and (not is_dialog_eligible(dialog, context)
                                             or dialog.dialog_id in self._resume_completed_ids):
                reasons = (ineligibility_reasons(dialog, context)
                           or ["already done before this session was stopped"])
                logger.info(f"Skipped minidialog {dialog.dialog_id}: {' and '.join(reasons)}")
                continue

            self.conversation_state.add_dialog_id(self.session_id, dialog.dialog_id)

            dialog_start = {
                "role": "system",
                "type": "dialog_start",
                "dialog_id": dialog.dialog_id,
                "agenda_index": agenda_index,
            }
            if step.inserted_by is not None:
                dialog_start["inserted_by"] = step.inserted_by
            session_history.append(dialog_start)

            dialog.set_event_bus(self._bus)

            # dialog.run is async; await it directly inside the session event loop.
            error = None
            try:
                await dialog.run(
                    self.agent,
                    session_history,
                    self.conversation_state.topics_of_interest,
                    self.conversation_state.user_model,
                    self.registry
                )
            except Exception as e:
                logger.error(f"Running dialog {dialog.dialog_id} failed: {e}")
                error = f"{type(e).__name__}: {e}"

            dialog_end = {
                "role": "system",
                "type": "dialog_end",
                "dialog_id": dialog.dialog_id
            }
            if error:
                dialog_end["error"] = error
            session_history.append(dialog_end)

            self.conversation_state.completed_dialogs.append(dialog.dialog_id)
            context.mark_completed(dialog.dialog_id)

    def _resume_position(self, agenda):
        """Where on the agenda a resumed session continues: ``(start_index, progress)``.

        Each ``dialog_start`` logs the agenda item it came from (``agenda_index``). The session
        continues at the item of the last dialog that started, with that item's progress (dialogs
        finished, seconds spent) so a timed slot only runs for its remaining time; items before it
        are done. A dialog that was interrupted does not count as finished, so it can run again. Sessions logged before ``agenda_index`` existed continue after the last fixed
        dialog (plain dialog id) that already ran, so earlier slots are not run again.
        """
        if not self._resume_events and not self._resume_completed_ids:
            return 0, {}

        starts = [e for e in self._resume_events
                  if isinstance(e, dict) and e.get("type") == "dialog_start"
                  and isinstance(e.get("agenda_index"), int)]
        if starts:
            index = starts[-1]["agenda_index"]
            if 0 <= index < len(agenda):
                count = self._finished_per_agenda_item(self._resume_events).get(index, 0)
                elapsed = self._seconds_in_agenda_item(self._resume_events, index)
                item = coerce_agenda_item(agenda[index])
                periodic = getattr(item, "periodic", None)
                insert = (self._insert_progress(periodic, INSERTED_BY_SLOT, agenda_index=index)
                          if periodic is not None else None)
                return index, {index: SlotProgress(count=count, elapsed=elapsed, insert=insert)}
            logger.warning(f"Logged agenda item {index} is not on this agenda; resuming from the start.")
            return 0, {}

        last_fixed = None
        for index, item in enumerate(agenda):
            try:
                item = coerce_agenda_item(item)
            except ValueError:
                continue
            if isinstance(item, DialogRef) and item.id in self._resume_completed_ids:
                last_fixed = index
        return (last_fixed + 1, {}) if last_fixed is not None else (0, {})

    def _agenda_insert_progress(self) -> dict:
        """How far each agenda-wide insert got in the stopped session, by position in `self.inserts`.

        Inserts whose period had not started yet are left out.
        """
        progress = {position: self._insert_progress(config, inserted_by_agenda(position))
                    for position, config in enumerate(self.inserts)}
        return {position: p for position, p in progress.items() if p is not None}

    def _stopped_after_insert(self) -> bool:
        """Whether the last dialog that finished in the stopped session was a periodic insert."""
        current, after_insert = None, False
        for event in self._resume_events:
            if not isinstance(event, dict):
                continue
            if event.get("type") == "dialog_start":
                current = event
            elif event.get("type") == "dialog_end" and current is not None:
                after_insert = current.get("inserted_by") is not None
                current = None
        return after_insert

    def _insert_progress(self, config, name, agenda_index=None):
        """Replay the stopped session's events to find how far one periodic insert got.

        ``name`` is the ``inserted_by`` of its dialogs. With ``agenda_index`` it is that slot's own
        insert, which starts with the slot and counts only its dialogs; without it, an agenda-wide
        one. Returns ``None`` if its period had not started.
        """
        in_slot = agenda_index is not None
        progress = None
        clock = 0.0     # seconds the session was running, leaving out the time it was stopped
        started = 0.0   # the clock when the period started
        last_seen = None
        current = None
        current_start = 0.0
        for event in self._resume_events:
            if not isinstance(event, dict):
                continue
            when = self._event_time(event)
            if when is not None:
                if last_seen is not None and event.get("type") != "session_resume":
                    clock += max((when - last_seen).total_seconds(), 0.0)
                last_seen = when

            if event.get("type") == "dialog_start":
                current, current_start = event, clock
                inserted_by = event.get("inserted_by")
                if progress is None:
                    starts_now = (event.get("agenda_index") == agenda_index and inserted_by in (None, name)
                                  if in_slot else config.start_after is None)
                    if starts_now:
                        progress, started = InsertProgress(), clock
                if (not in_slot and progress is not None and inserted_by is None
                        and event.get("dialog_id") == config.stop_before):
                    progress.stopped = True
            elif event.get("type") == "dialog_end" and current is not None \
                    and current.get("dialog_id") == event.get("dialog_id"):
                inserted_by = current.get("inserted_by")
                if inserted_by == name and progress is not None \
                        and (not in_slot or current.get("agenda_index") == agenda_index):
                    progress.inserted += 1
                    progress.dialogs = 0
                    progress.last_insert_start = current_start - started
                    progress.last_insert_end = clock - started
                elif inserted_by is None and progress is not None:
                    if ((not in_slot or current.get("agenda_index") == agenda_index)
                            and config.counts(self.registry.get_by_id(event.get("dialog_id")))):
                        progress.dialogs += 1
                elif inserted_by is None and not in_slot and event.get("dialog_id") == config.start_after:
                    progress, started = InsertProgress(), clock
                current = None
        if progress is not None:
            progress.elapsed = clock - started
        return progress

    @staticmethod
    def _event_time(event):
        """When ``event`` was logged, or ``None`` without a readable timestamp."""
        try:
            return datetime.strptime(event.get("timestamp"), TIMESTAMP_FORMAT)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _interrupted_dialog_ids(events) -> set:
        """Ids of dialogs whose last ``dialog_start`` has no ``dialog_end`` after it."""
        open_ids = set()
        for event in events:
            if not isinstance(event, dict):
                continue
            if event.get("type") == "dialog_start":
                open_ids.add(event.get("dialog_id"))
            elif event.get("type") == "dialog_end":
                open_ids.discard(event.get("dialog_id"))
        return {dialog_id for dialog_id in open_ids if dialog_id}

    @staticmethod
    def _finished_per_agenda_item(events) -> dict:
        """How many dialogs finished (``dialog_end`` logged) per ``agenda_index``, without periodic inserts."""
        finished = {}
        current = None
        for event in events:
            if not isinstance(event, dict):
                continue
            if event.get("type") == "dialog_start":
                current = event
            elif event.get("type") == "dialog_end" and current is not None \
                    and current.get("dialog_id") == event.get("dialog_id"):
                index = current.get("agenda_index")
                if isinstance(index, int) and current.get("inserted_by") is None:
                    finished[index] = finished.get(index, 0) + 1
                current = None
        return finished

    @staticmethod
    def _seconds_in_agenda_item(events, index) -> float:
        """Seconds the session spent in agenda item ``index``, summed over every run of it.

        Time in an item runs from its first ``dialog_start`` until a dialog from another item
        starts or the run stops (``session_end``); a run with neither counts up to its last event.
        """
        total = 0.0
        entered = None
        last_seen = None
        for event in events:
            if not isinstance(event, dict):
                continue
            when = SessionManager._event_time(event)
            if when is None:
                continue
            is_start = event.get("type") == "dialog_start" and isinstance(event.get("agenda_index"), int)
            if entered is not None and (event.get("type") == "session_end"
                                        or (is_start and event["agenda_index"] != index)):
                total += (when - entered).total_seconds()
                entered = None
            if entered is None and is_start and event["agenda_index"] == index:
                entered = when
            last_seen = when
        if entered is not None and last_seen is not None:
            total += (last_seen - entered).total_seconds()
        return max(total, 0.0)

    def _log_turn_event(self, event: dict) -> None:
        """Log the times of a listen or of the robot's speech (see `nardial.turn_log`)."""
        # Speech or listening that is cancelled by Ctrl+C ends after session_end, which must stay the last event.
        if not self._session_end_logged:
            self._session_history.append(event)

    def _log_session_end(self, completed: bool, reason: str) -> None:
        """Log the session_end event, once per session."""
        history = getattr(self, "_session_history", None)
        if history is None or getattr(self, "_session_end_logged", False):
            return
        self._session_end_logged = True
        history.append({"role": "system", "type": "session_end", "completed": completed, "reason": reason})

    # After Ctrl+C, how long the normal shutdown (e.g. SIC's) may take before the process is ended
    # anyway. None waits indefinitely.
    STOP_GRACE_SECONDS: float | None = 5.0

    def _install_stop_handlers(self):
        """Log session_end when the program is stopped with Ctrl+C (or Ctrl+Break/SIGTERM), and make sure
        the program then really stops.

        The SIC framework replaces Python's Ctrl+C handling with its own handler, which shuts down the
        devices and ends the process (``os._exit``): no exception reaches the session, so it could not
        log why it ended. This handler goes in front of the one already installed (SIC's or Python's
        default): it logs the session end and then calls it.

        SIC's shutdown can hang (e.g. while stopping the desktop microphone), and SIC ignores Ctrl+C
        while it is shutting down. So when the shutdown has not finished after ``STOP_GRACE_SECONDS``,
        or when Ctrl+C is pressed again, the process is ended at once. Returns a function that puts the
        previous handlers back.
        """
        if threading.current_thread() is not threading.main_thread():
            return lambda: None  # signal handlers can only be set from the main thread
        previous = {}
        watchdog = []

        def force_exit(message):
            logger.warning(message)
            os._exit(1)

        def handler(signum, frame):
            if watchdog:
                force_exit("Stopped again: ending the program now.")
            self._log_session_end(completed=False, reason="stopped")
            if self.STOP_GRACE_SECONDS is not None:
                timer = threading.Timer(
                    self.STOP_GRACE_SECONDS, force_exit,
                    args=(f"Shutdown did not finish within {self.STOP_GRACE_SECONDS:g} s: ending the program now.",))
                timer.daemon = True
                timer.start()
                watchdog.append(timer)
            logger.info("Stopping... (press Ctrl+C again to end the program at once)")
            original = previous.get(signum)
            if callable(original):
                original(signum, frame)
            elif original != signal.SIG_IGN:
                raise KeyboardInterrupt

        signals = [signal.SIGINT, signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):  # Ctrl+Break on Windows
            signals.append(signal.SIGBREAK)
        for sig in signals:
            try:
                previous[sig] = signal.getsignal(sig)
                signal.signal(sig, handler)
            except (ValueError, OSError):
                previous.pop(sig, None)

        def restore():
            for timer in watchdog:
                timer.cancel()  # the program stopped in time
            for sig, original in previous.items():
                try:
                    signal.signal(sig, original if original is not None else signal.SIG_DFL)
                except (ValueError, OSError):
                    pass

        return restore

    @staticmethod
    def _stop_reason(exc: BaseException) -> str:
        """Why a session ended early, for the session_end event."""
        if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError, SystemExit)):
            return "stopped"
        return f"error: {type(exc).__name__}: {exc}"

    async def condense_topics(self, topics_of_interest):
        """
        Reduce a list of topics of interest into concise keywords using the LLM.

        Falls back to the original list if extraction fails.

        :param topics_of_interest: List of topic strings.
        :return: Condensed list of topic keywords.
        """
        try:
            result = await self.agent.extract_topics_with_llm(list(topics_of_interest))
            if self.print_session_history:
                logger.debug(f"Condensed topics: {result}")
            return result
        except Exception as e:
            logger.warning(f"Topic condensation failed: {e}")
            return topics_of_interest
