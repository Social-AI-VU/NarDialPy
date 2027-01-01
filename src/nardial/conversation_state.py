from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from datetime import datetime
import itertools
import os
import json
import logging
import re
import tempfile
import time

from .private_folder import keep_out_of_git
from .user_model import UserModel, variables_only
from .session_log import now_timestamp

logger = logging.getLogger(__name__)


def _retry_while_locked(action, retry=True):
    """Run ``action``, trying again for about half a second while the file is in use by another program.

    On Windows a file that another program (e.g. a virus scanner) has open cannot be replaced, and
    sometimes not read, which raises PermissionError. This usually lasts only a moment.
    """
    for delay in (0.02, 0.05, 0.1, 0.15, 0.2) if retry else ():
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()


class Session:
    """
    Represents a single conversation session.

    A session contains:
    - Metadata about the interaction (participant, run_id, timestamps)
    - The ordered sequence of events (dialog execution history)
    - Dialog IDs executed during the session
    - A summary (e.g., extracted topics, user model updates)

    Parameters
    ----------
    session_id : str
        Unique identifier for the session (e.g., "sess_0001").
    participant_id : str, optional
        Identifier of the user participating in the session.
    run_id : str, optional
        Identifier for this execution run (useful for experiments/logging).
    metadata : dict, optional
        Arbitrary metadata associated with the session.
    started_at : str, optional
        When the session started, ``YYYY-MM-DD HH:MM:SS`` (auto-generated if not provided).
    ended_at : str, optional
        Only in sessions saved by earlier versions; kept as is. A session's end is now its
        ``session_end`` event (see `session_completed()`).
    events : list of dict, optional
        Event history (e.g., dialog start/end, user/system actions).
    dialog_ids : list of str, optional
        Ordered list of dialog IDs executed in this session.
    summary : dict, optional
        Aggregated session-level information (topics, user model, etc.).
    """

    def __init__(self, session_id: str, participant_id: Optional[str] = None, run_id: Optional[str] = None,
                 metadata: Optional[Dict[str, Any]] = None, started_at: Optional[str] = None, ended_at: Optional[str] = None,
                 events: Optional[List[Dict[str, Any]]] = None, dialog_ids: Optional[List[str]] = None,
                 summary: Optional[Dict[str, Any]] = None) -> None:
        self.session_id = session_id
        self.participant_id = participant_id
        self.run_id = run_id
        self.metadata = metadata or {}
        self.started_at = started_at or now_timestamp()
        if ended_at is not None:
            self.ended_at = ended_at  # from a file saved by an earlier version
        self.events: List[Dict[str, Any]] = events or []
        self.dialog_ids: List[str] = dialog_ids or []
        self.summary: Dict[str, Any] = summary or {}


def session_completed(session: Union[Session, Dict[str, Any]]) -> bool:
    """Whether a session finished: it has a ``session_end`` event with ``completed: true``.

    Sessions saved by earlier versions have no such event; for those, an ``ended_at`` means finished.
    A session stopped with Ctrl+C, crashed, or killed is not completed, so ``resume=True`` continues it.
    """
    data = session.__dict__ if isinstance(session, Session) else session
    if data.get("ended_at"):
        return True
    return any(ev.get("type") == "session_end" and ev.get("completed") is True
               for ev in data.get("events") or [] if isinstance(ev, dict))


def saved_session_number(session: Union[Session, Dict[str, Any]], position: int) -> int:
    """A session's number. Sessions of earlier versions did not save it: those count by ``position`` (from 1)."""
    data = session.__dict__ if isinstance(session, Session) else session
    number = (data.get("metadata") or {}).get("session_number")
    return number if isinstance(number, int) and not isinstance(number, bool) else position


class ConversationState:
    """
    Manages persistent conversation state across sessions and participants.

    This class provides:
    - Session tracking (start/end, events, dialog execution)
    - Cross-session continuity:
        * completed_dialogs
        * user_model (arbitrary structured data)
        * topics_of_interest
    - Persistent storage of per-participant transcripts

    Data is stored as JSON files under:
        <base_dir>/participants/{participant_id}.json

    If no participant_id is provided, a shared anonymous transcript is used.

    Attributes
    ----------
    participant_id : str or None
        Current participant identifier.
    completed_dialogs : list of str
        Dialog IDs that have been completed across sessions.
    user_model : dict
        Accumulated user-specific information.
    topics_of_interest : list of str
        Extracted topics from past interactions.
    sessions : list of Session
        All sessions associated with the current participant.

    Notes
    -----
    - State is automatically loaded on initialization.
    - State must be explicitly saved (via `save()` or `end_session()`).
    - Dialog continuity is maintained across sessions.
    """

    # Shared transcript key used when participant_id is None.
    ANONYMOUS_PARTICIPANT_ID = "__unknown__"

    def __init__(
            self,
            base_dir: Optional[str] = None,
            participant_id: Optional[str] = None,
            use_json_file: bool = False,
            persist_state: bool = True,
            use_redis_datastore: bool = True,
            require_redis_datastore: bool = False,
    ) -> None:
        """
        Initialize the conversation state manager.

        Parameters
        ----------
        base_dir : str, optional
            Base directory for storing participant transcripts.
            Defaults to the current working directory.
        participant_id : str, optional
            Identifier for the current user.
        use_json_file : bool, optional
            If True, persist/load shared continuity JSON in addition to participant transcripts.
            If False (default), continuity is backed by UserModel.
        persist_state : bool, optional
            If False, nothing is written to disk or to the Redis datastore: sessions, user model
            and continuity only exist in memory.
        use_redis_datastore : bool, optional
            If False, the user model is kept in memory and SIC's Redis datastore component is not
            used. SIC's Redis pub/sub connection is not affected.
        require_redis_datastore : bool, optional
            If True, raise a RuntimeError when the user model cannot be read from or saved to the
            Redis datastore at the start, instead of continuing in memory.
        """
        if require_redis_datastore:
            if not persist_state or not use_redis_datastore:
                raise ValueError("require_redis_datastore=True cannot be combined with "
                                 "persist_state=False or use_redis_datastore=False")
            if participant_id is None:
                raise ValueError("require_redis_datastore=True needs a participant_id: "
                                 "without one, nothing is saved to the Redis datastore")
        self.participant_id = participant_id
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.use_json_file = use_json_file
        self.persist_state = persist_state
        # Whether variables of this participant can be in the datastore, also when it is not available now.
        self._expects_datastore = use_redis_datastore and persist_state and participant_id is not None

        # Optional shared continuity file.
        self.path = self.base_dir / "conversation_state.json"
        if self.use_json_file and self.persist_state:
            self.path.parent.mkdir(parents=True, exist_ok=True)

        self.completed_dialogs: List[str] = []
        self.topics_of_interest: List[str] = []
        self.sessions: List[Session] = []
        # Participant files that could not be saved, with the file used instead (see _save_to_fallback_file()).
        self._fallback_paths: Dict[Path, Path] = {}

        # participants folder inside caller's project
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.participants_dir = self.base_dir / "participants"
        if self.persist_state:
            self.participants_dir.mkdir(parents=True, exist_ok=True)
            keep_out_of_git(self.participants_dir)

        if self.use_json_file:
            self.load_state_from_json()

        # The datastore component stores the user model beyond this session, so persist_state=False
        # leaves it out. SIC's own Redis connection (pub/sub) is separate and stays in use.
        self.user_model = UserModel(participant_id=self.participant_id,
                                    use_redis_datastore=use_redis_datastore and persist_state,
                                    require_redis_datastore=require_redis_datastore)

        if self.participant_id is not None:
            self.restore_participant_state()

    def restore_participant_state(self) -> None:
        logger.info(f"Using participant_id={self.participant_id}")
        self.user_model.set_participant(self.participant_id)

        # Load continuity from Redis (default) or JSON file (opt-in).
        if self.use_json_file:
            pid_completed, pid_topics = self.load_participant_continuity(participant_id=self.participant_id)
            self.completed_dialogs = list(pid_completed or [])
            self.topics_of_interest = pid_topics or []
            if self.persist_state and not self.user_model.has_datastore:
                self.user_model.restore_variables(self._last_saved_variables(self._completed_sessions()))
        elif self.persist_state and not self.user_model.has_datastore:
            # No datastore: continue with what the participant file knows of the completed sessions.
            sessions = self._completed_sessions()
            self.completed_dialogs = self._collect_dialog_ids(sessions)
            self.topics_of_interest = self._collect_topics_from_summaries(sessions)
            self.user_model.restore_variables(self._last_saved_variables(sessions))
        else:
            self.completed_dialogs = list(self.user_model.get_completed_dialogs())
            self.topics_of_interest = self.user_model.get_topics_of_interest()

    def _completed_sessions(self) -> List[Session]:
        """This participant's saved sessions that completed."""
        return [Session(**s) for s in self._persisted_sessions_data(self.participant_id) if session_completed(s)]

    @staticmethod
    def _last_saved_variables(sessions: List[Session]) -> Dict[str, Any]:
        """The variables at the end of the last of these sessions that saved them.

        They are saved when a session completes, so an interrupted session has none.
        """
        for session in reversed(sessions):
            variables = (session.summary or {}).get("user_model")
            if isinstance(variables, dict):
                return variables_only(variables)
        return {}

    def load_participant_continuity(self, participant_id: Optional[str]) -> tuple[set[str], List[str]]:
        safe_id = self._sanitize_participant_id(participant_id)
        path = self.participants_dir / f"{safe_id}.json"
        if not path.exists():
            return set(), []

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}

            summary = data.get("summary") or {}
            completed = set(summary.get("dialog_ids_seen") or [])
            topics = list(summary.get("topics_of_interest") or [])

            return completed, topics
        except Exception:
            return set(), []

    def load_state_from_json(self) -> None:
        if not self.path.exists():
            self._initialize_empty_state()
            return

        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
        except Exception:
            # corrupted file fallback
            self._initialize_empty_state()
            return

        self.completed_dialogs = data.get("completed_dialogs", [])
        self.topics_of_interest = data.get("topics_of_interest", [])
        self.sessions = [Session(**s) for s in data.get("sessions", [])]

    def _initialize_empty_state(self) -> None:
        self.completed_dialogs = []
        self.topics_of_interest = []
        self.sessions = []

        if self.use_json_file:
            self.save_state_to_json()  # create file immediately

    def save_state_to_json(self) -> None:
        if not self.use_json_file or not self.persist_state:
            return
        data = {
            "completed_dialogs": self.completed_dialogs,
            "topics_of_interest": self.topics_of_interest,
            "sessions": [s.__dict__ for s in self.sessions],
        }
        self._atomic_write_json(self.path, data)

    # Backward-compatible wrapper for existing callers/tests.
    def save(self) -> None:
        self.save_participant_transcript(self.participant_id)

    def start_session(self, metadata: Optional[Dict[str, Any]] = None, *, participant_id: Optional[str] = None, run_id: Optional[str] = None,
                      session_number: Optional[int] = None) -> str:
        """
        Create and register a new session.

        Parameters
        ----------
        metadata : dict, optional
            Additional session metadata.
        participant_id : str, optional
            Override participant ID for this session.
        run_id : str, optional
            Identifier for this run.
        session_number : int, optional
            Number of this session for the participant, saved in its metadata. Defaults to the number
            after the participant's last session. Differs from the session ID when a session is repeated.

        Returns
        -------
        str
            The generated session ID.
        """
        # Count sessions already saved for this participant in earlier runs too, so a new
        # run gets the next number instead of reusing sess_0001.
        known_ids = {s.session_id for s in self.sessions}
        known_ids.update(s.get("session_id") for s in self._persisted_sessions_data(participant_id))
        sid = f"sess_{len(known_ids) + 1:04d}"
        while sid in known_ids:
            sid = f"sess_{int(sid[5:]) + 1:04d}"
        if session_number is None and participant_id is not None:
            session_number = (self.last_session_number(participant_id) or 0) + 1
        if session_number is not None:
            metadata = {**(metadata or {}), "session_number": session_number}
        session = Session(session_id=sid, participant_id=participant_id, run_id=run_id, metadata=metadata)
        self.sessions.append(session)
        return sid

    def _session_numbers(self, participant_id: Optional[str]) -> Dict[str, int]:
        """The number of each session of this participant by session ID, saved and in memory, in order."""
        target_id = self._sanitize_participant_id(participant_id)
        in_memory = {s.session_id: s.__dict__ for s in self.sessions
                     if self._sanitize_participant_id(s.participant_id) == target_id}
        sessions = {s.get("session_id"): s for s in self._persisted_sessions_data(participant_id)}
        sessions.update(in_memory)
        return {sid: saved_session_number(s, position) for position, (sid, s) in enumerate(sessions.items(), 1)}

    def last_session_number(self, participant_id: Optional[str]) -> Optional[int]:
        """Number of the participant's last session, or ``None`` without earlier sessions."""
        return next(reversed(self._session_numbers(participant_id).values()), None)

    def current_session_number(self) -> int:
        """Number of the session that was started last (from 1)."""
        if self.participant_id is None or not self.sessions:
            return len(self.sessions)  # without a participant, sessions of earlier runs are of other people
        current = self.sessions[-1]
        return self._session_numbers(current.participant_id)[current.session_id]

    def add_events(self, session_id: str, events: List[Dict[str, Any]]) -> None:
        """
        Append events to a session.

        Parameters
        ----------
        session_id : str
            Target session ID.
        events : list of dict
            Events to append (e.g., dialog start/end markers).
        """
        sess = self._get_session(session_id)
        sess.events.extend(list(events or []))

    def record_event(self, session_id: str, event: Dict[str, Any], save: bool = True) -> None:
        """
        Append one event to a session and save the participant log straight away.

        Used for every event during a session, so the log on disk is complete up to
        the moment the interaction is stopped.

        Parameters
        ----------
        session_id : str
            Target session ID.
        event : dict
            The event, including its timestamp.
        save : bool
            When False, the event is saved together with the next one.
        """
        sess = self._get_session(session_id)
        sess.events.append(event)
        if not save:
            return
        target_participant_id = sess.participant_id if sess.participant_id is not None else self.participant_id
        self.save_participant_transcript(target_participant_id, announce=False)

    def add_dialog_id(self, session_id: str, dialog_id: str) -> None:
        """
        Record a dialog ID executed during a session.

        Ensures uniqueness while preserving order.

        Parameters
        ----------
        session_id : str
            Target session ID.
        dialog_id : str
            Dialog identifier.
        """
        sess = self._get_session(session_id)
        if sess.dialog_ids is None:
            sess.dialog_ids = []
        if dialog_id not in sess.dialog_ids:
            sess.dialog_ids.append(dialog_id)

    def end_session(self,
                    session_id: str,
                    completed_ids: Optional[Union[List[str], set]] = None,
                    user_model: Optional[Dict[str, Any]] = None,
                    topics_of_interest: Optional[List[str]] = None,
                    extra_summary: Optional[Dict[str, Any]] = None) -> None:
        """
        Finalize a session and merge results into global state.

        Parameters
        ----------
        session_id : str
            Session to finalize.
        completed_ids : list or set, optional
            Dialog IDs completed during the session.
        user_model : dict, optional
            Updates to the persistent user model.
        topics_of_interest : list of str, optional
            Topics extracted from the session.
        extra_summary : dict, optional
            Additional summary fields.

        Behavior
        --------
        - Adds a completed ``session_end`` event if the session has none yet
        - Updates session summary
        - Merges dialog continuity across sessions
        - Updates user model and interests
        - Saves transcript to disk
        """
        sess = self._get_session(session_id)
        # SessionManager logs session_end itself; code that calls end_session() directly gets one here.
        if not any(isinstance(ev, dict) and ev.get("type") == "session_end" for ev in sess.events):
            sess.events.append({"timestamp": now_timestamp(), "role": "system", "type": "session_end",
                                "completed": True, "reason": "completed"})
        user_model_snapshot: Dict[str, Any] = {}
        if isinstance(user_model, dict):
            user_model_snapshot = dict(user_model)
        elif isinstance(user_model, UserModel):
            try:
                user_model_snapshot = dict(user_model.as_dict())
            except Exception:
                user_model_snapshot = {}
        elif user_model is not None:
            try:
                user_model_snapshot = dict(user_model)
            except Exception:
                user_model_snapshot = {}

        sess.summary = {
            "user_model": user_model_snapshot,
            "topics_of_interest": topics_of_interest or [],
            **(extra_summary or {})
        }

        if not completed_ids and not sess.dialog_ids:
            self._derive_dialog_ids_from_events(sess)

        if completed_ids:
            normalized_completed_ids = [str(did).strip() for did in completed_ids if str(did).strip()]
            if not sess.dialog_ids:
                sess.dialog_ids = normalized_completed_ids
            self._merge_completed(normalized_completed_ids)
        elif sess.dialog_ids:
            self._merge_completed(sess.dialog_ids)

        if user_model:
            self.user_model.update(user_model)
        if topics_of_interest:
            self._merge_interests(topics_of_interest)

        # Persist continuity to Redis (always, regardless of use_json_file).
        pid = sess.participant_id
        if pid:
            self.user_model.set_participant(pid)
            self.user_model.save_continuity(
                completed_dialogs=list(self.completed_dialogs),
                topics_of_interest=list(self.topics_of_interest),
            )

        # Write per-participant JSON transcript.
        target_participant_id = sess.participant_id if sess.participant_id is not None else self.participant_id
        self.save_participant_transcript(target_participant_id)

    def _get_session(self, session_id: str) -> Session:
        """Retrieve a session by ID."""
        for s in self.sessions:
            if s.session_id == session_id:
                return s
        raise KeyError(f"Session {session_id} not found")

    def _merge_completed(self, completed_ids: Union[List[str], set]) -> None:
        """Merge completed dialog IDs into global state."""
        prev = set(self.completed_dialogs)
        self.completed_dialogs = list(prev.union(set(completed_ids)))

    def _merge_interests(self, topics: List[str]) -> None:
        """Merge and deduplicate topics of interest."""
        seen = {str(x).strip().lower() for x in self.topics_of_interest}
        for t in topics or []:
            k = str(t).strip().lower()
            if k and k not in seen:
                self.topics_of_interest.append(t)
                seen.add(k)

    @staticmethod
    def _derive_dialog_ids_from_events(sess: Session) -> None:
        """
        Derive dialog IDs from session events if not explicitly recorded.

        Looks for 'dialog_start' and 'dialog_end' events.
        """
        ids: List[str] = []
        seen = set()
        for ev in sess.events or []:
            if ev.get("type") in {"dialog_start", "dialog_end"}:
                did = ev.get("dialog_id")
                if isinstance(did, str):
                    k = did.strip()
                    if k and k not in seen:
                        ids.append(k)
                        seen.add(k)
        if ids:
            sess.dialog_ids = ids

    def save_participant_transcript(self, participant_id: Optional[str], keep_persisted: bool = True,
                                    announce: bool = True) -> None:
        """
        Save all sessions for a participant to a JSON transcript file.

        When the file stays in use by another program, the sessions are saved to
        ``<id> (1).json`` (or the next free number) instead. The next save that succeeds merges
        such files into the participant file and removes them.

        Parameters
        ----------
        participant_id : str or None
            Target participant identifier.
        keep_persisted : bool, optional
            Keep the sessions already in the file from earlier runs (default). In-memory
            sessions replace persisted ones with the same session ID. `truncate_from_session()`
            passes False, since it writes exactly the sessions it kept.
        announce : bool, optional
            Print where the file was saved (default). Off for the save after every event.

        Does nothing when ``persist_state`` is False.
        """
        if not self.persist_state:
            return
        target_id = self._sanitize_participant_id(participant_id)
        path = Path(self.participants_dir) / f"{target_id}.json"

        in_memory = [
            s for s in self.sessions
            if self._sanitize_participant_id(s.participant_id) == target_id
        ]
        # While saving to a fallback file, try the participant file only once per save, so the
        # interaction does not wait for it after every event.
        retry = path not in self._fallback_paths
        persisted: List[Dict[str, Any]] = []
        try:
            persisted, merged_fallbacks = self._read_participant_files(participant_id, retry=retry)
            payload = self._transcript_payload(participant_id, in_memory, persisted if keep_persisted else [])
            self._atomic_write_json(path, payload, announce=announce, retry=retry)
        except PermissionError:
            if not keep_persisted:
                raise  # the sessions to drop would still be in the participant file
            self._save_to_fallback_file(path, self._transcript_payload(participant_id, in_memory, persisted),
                                        announce=announce)
            return
        self._fallback_paths.pop(path, None)
        for fallback in merged_fallbacks:
            try:
                fallback.unlink()
            except OSError:
                pass

    def _transcript_payload(self, participant_id: Optional[str], in_memory: List[Session],
                            persisted: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The contents of a participant file; in-memory sessions replace persisted ones with the same ID."""
        in_memory_ids = {s.session_id for s in in_memory}
        sessions = [Session(**s) for s in persisted if s.get("session_id") not in in_memory_ids] + in_memory
        return {
            "participant_id": participant_id if participant_id is not None else self.ANONYMOUS_PARTICIPANT_ID,
            "sessions": [s.__dict__ for s in sessions],
            "summary": {
                "total_sessions": len(sessions),
                "dialog_ids_seen": self._collect_dialog_ids(sessions),
                "topics_of_interest": self._collect_topics_from_summaries(sessions),
                "last_updated": now_timestamp(),
            },
        }

    def _save_to_fallback_file(self, path: Path, payload: Dict[str, Any], announce: bool) -> None:
        """Save next to a participant file that is in use, as ``<id> (1).json``, ``<id> (2).json``, etc.

        No participant ID gives such a name: spaces and brackets are replaced in file names.
        """
        current = self._fallback_paths.get(path)
        numbered = (path.with_name(f"{path.stem} ({n}).json") for n in itertools.count(1))
        free = itertools.islice((p for p in numbered if not p.exists()), 3)
        for fallback in [current, *free] if current else free:
            try:
                self._atomic_write_json(fallback, payload, announce=announce)
            except PermissionError as e:
                error = e
                continue
            if fallback != current:
                self._fallback_paths[path] = fallback
                logger.warning(f"{path} is in use by another program. "
                               f"Saving to '{fallback.name}' instead, until it is free.")
            return
        raise error

    @staticmethod
    def _sanitize_participant_id(participant_id: Optional[str]) -> str:
        """
        Normalize participant IDs to safe filesystem names.
        """
        if participant_id is None:
            return ConversationState.ANONYMOUS_PARTICIPANT_ID
        s = str(participant_id).strip()
        s = re.sub(r"\s+", "_", s)
        s = re.sub(r"[^A-Za-z0-9._-]", "_", s)
        reserved = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}
        if s.upper() in reserved:
            s = f"_{s}"
        return s or "participant"

    @staticmethod
    def _collect_dialog_ids(sessions: List[Session]) -> List[str]:
        """Collect unique dialog IDs across sessions."""
        seen, ids = set(), []
        for s in sessions:
            for did in s.dialog_ids or []:
                k = str(did).strip()
                if k and k not in seen:
                    ids.append(k)
                    seen.add(k)
        return ids

    @staticmethod
    def _collect_topics_from_summaries(sessions: List[Session]) -> List[str]:
        """Collect unique topics across session summaries."""
        seen, topics = set(), []
        for s in sessions:
            for t in (s.summary or {}).get("topics_of_interest") or []:
                if isinstance(t, str):
                    k = t.strip().lower()
                    if k and k not in seen:
                        topics.append(t)
                        seen.add(k)
        return topics

    def _persisted_sessions_data(self, participant_id: Optional[str]) -> List[Dict[str, Any]]:
        """Session dicts already saved for this participant (may be empty), including fallback files."""
        return self._read_participant_files(participant_id)[0]

    def _read_participant_files(self, participant_id: Optional[str],
                                retry: bool = True) -> tuple[List[Dict[str, Any]], List[Path]]:
        """The sessions in `participants/<id>.json` and its fallback files, and the fallback files read.

        Raises PermissionError when a file stays locked: treating it as empty could overwrite its sessions.
        """
        path = self.participants_dir / f"{self._sanitize_participant_id(participant_id)}.json"
        fallbacks = [p for p in self.participants_dir.glob("* (*).json")
                     if re.fullmatch(re.escape(path.stem) + r" \(\d+\)", p.stem)]
        sessions: List[Dict[str, Any]] = []
        read = []
        for file in [path, *fallbacks]:
            try:
                data = json.loads(_retry_while_locked(lambda: file.read_text(encoding="utf-8"), retry)) or {}
                found = [s for s in data.get("sessions") or [] if isinstance(s, dict)]
            except PermissionError:
                raise
            except Exception:
                continue
            read.append(file)
            # Of a session that is in more than one file, the version with the most events is the newest.
            known = {s.get("session_id"): i for i, s in enumerate(sessions)}
            for s in found:
                i = known.get(s.get("session_id"))
                if i is None:
                    sessions.append(s)
                elif len(s.get("events") or []) >= len(sessions[i].get("events") or []):
                    sessions[i] = s
        return sessions, [file for file in read if file != path]

    def _load_participant_transcript(self) -> Dict[str, Any]:
        """Load this participant's full persisted transcript (all sessions), if any.

        `self.sessions` starts empty on every new `ConversationState` instance
        (see `restore_participant_state()`) -- it is never repopulated from
        disk on init. `count_completed_sessions()`, `truncate_from_session()`,
        and `find_incomplete_session()` need the full session list (including
        whether each one completed) regardless of that, so they read the persisted
        `participants/<id>.json` transcript (and its fallback files) directly instead.
        Returns `{}` when there is no participant.
        """
        if self.participant_id is None:
            return {}
        return {"sessions": self._persisted_sessions_data(self.participant_id)}

    def count_sessions(self) -> int:
        """Number of this participant's persisted sessions, also those that did not complete."""
        return len(self._load_participant_transcript().get("sessions") or [])

    def count_completed_sessions(self) -> int:
        """Number of this participant's persisted sessions that completed (see `session_completed()`).

        Reads the persisted transcript (see `_load_participant_transcript()`)
        rather than the in-memory `sessions` list, so this reflects prior
        sessions across process restarts.
        """
        data = self._load_participant_transcript()
        sessions_data = data.get("sessions") or []
        return sum(1 for s in sessions_data if isinstance(s, dict) and session_completed(s))

    def truncate_from_session(self, from_session: int) -> None:
        """Drop the persisted sessions from session number `from_session` onward.

        Keeps the sessions before the first one with this number or a higher one. The finished
        dialogs, topics and variables go back to what they were after the sessions that are kept,
        in the participant file and in the datastore. The old data is copied first
        (see `_back_up_participant()`).

        Parameters
        ----------
        from_session : int
            1-based session number; `from_session=1` drops everything.

        Raises
        ------
        RuntimeError
            When the old data cannot be read or copied, or the datastore cannot be changed.
        """
        sessions_data = self._load_participant_transcript().get("sessions") or []
        retained = list(itertools.takewhile(
            lambda item: saved_session_number(item[1], item[0]) < from_session, enumerate(sessions_data, 1)))
        retained = [Session(**data) for _, data in retained]
        if retained and not isinstance(retained[-1].summary.get("user_model"), dict):
            logger.warning("The last session that is kept was interrupted, so it has no saved variables. "
                           "Using the variables of the last completed session before it, if there is one.")
        if self._expects_datastore and not self.user_model.has_datastore:
            logger.warning("The Redis datastore is not available, so variables that are stored there are not reset.")
        self._reset_to(retained)
        logger.warning(f"History truncated to {len(retained)} session(s) for "
                       f"participant_id={self.participant_id!r}; completed_dialogs={self.completed_dialogs}")

    def start_over(self) -> None:
        """Remove everything of this participant: sessions, finished dialogs, topics and variables.

        The old data is copied first (see `_back_up_participant()`).

        Raises
        ------
        RuntimeError
            When the old data cannot be read, copied or removed. The participant must then not
            start, because old data could still be there.
        """
        if self._expects_datastore and not self.user_model.has_datastore:
            raise RuntimeError("Cannot start over: the Redis datastore is not available, so variables that are "
                               "stored there cannot be removed. Start the datastore (run-redis --skip-docker), "
                               "or use use_redis_datastore=False if this project does not use it.")
        self._reset_to([])
        logger.warning(f"Participant {self.participant_id!r} starts over: everything that was stored is removed.")

    def _reset_to(self, retained: List[Session]) -> None:
        """Make these sessions the participant's whole history, after copying the old data."""
        backup = self._back_up_participant()
        if backup is not None:
            logger.warning(f"The old data of participant {self.participant_id!r} is copied to {backup}")

        completed_dialogs = self._collect_dialog_ids(retained)
        topics_of_interest = self._collect_topics_from_summaries(retained)
        # The datastore first: if that fails, the participant file still has everything.
        self.user_model.replace_all(self._last_saved_variables(retained), completed_dialogs, topics_of_interest)

        self.sessions = retained
        self.completed_dialogs = completed_dialogs
        self.topics_of_interest = topics_of_interest
        self.save_participant_transcript(self.participant_id, keep_persisted=False)
        if self.use_json_file:
            self.save_state_to_json()

    def _back_up_participant(self) -> Optional[Path]:
        """Copy the participant's sessions and stored variables to ``participants/backups/``.

        Returns the path of the copy, or ``None`` when there is nothing to copy. Raises a RuntimeError
        when the old data cannot be read, because it would then be lost.
        """
        if not self.persist_state:
            return None
        safe_id = self._sanitize_participant_id(self.participant_id)
        path = self.participants_dir / f"{safe_id}.json"
        if path.exists():
            try:
                json.loads(_retry_while_locked(lambda: path.read_text(encoding="utf-8")))
            except ValueError as e:
                raise RuntimeError(f"{path} cannot be read, so it cannot be copied. "
                                   f"Repair the file or move it to another folder first. ({e})") from e
        sessions = [Session(**s) for s in self._persisted_sessions_data(self.participant_id)]
        variables = variables_only(self.user_model.stored_values())
        if not sessions and not variables:
            return None

        payload = self._transcript_payload(self.participant_id, [], [s.__dict__ for s in sessions])
        payload["variables"] = variables
        name = f"{safe_id}_{datetime.now():%Y-%m-%d_%H-%M-%S}"
        folder = self.participants_dir / "backups"
        names = itertools.chain([name], (f"{name}_{n}" for n in itertools.count(2)))
        backup = next(p for p in (folder / f"{n}.json" for n in names) if not p.exists())
        self._atomic_write_json(backup, payload, announce=False)
        return backup

    def find_incomplete_session(self) -> Optional[Session]:
        """Return the participant's last persisted session if it never ended.

        Reads the persisted transcript (see `_load_participant_transcript()`)
        since `self.sessions` starts empty on every new `ConversationState`
        instance -- a real crash mid-session means the *next* process's
        in-memory `sessions` list can't know about it otherwise. Returns
        `None` when there is no persisted history, or the last session
        already completed (see `session_completed()`).
        """
        data = self._load_participant_transcript()
        sessions_data = data.get("sessions") or []
        if not sessions_data:
            return None
        last = Session(**sessions_data[-1])
        return None if session_completed(last) else last

    @staticmethod
    def _atomic_write_json(path: Union[str, Path], data: Dict[str, Any], announce: bool = True,
                           retry: bool = True) -> None:
        """
        Safely write JSON to disk using an atomic replace.

        Prevents file corruption if the process is interrupted. Each write uses its own temporary
        file, so a save started from the Ctrl+C handler while another save is half-way cannot mix
        the two into one file.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        tmp_path = Path(tmp_name)

        def _serialize(obj):
            if isinstance(obj, Session):
                return obj.__dict__
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Type not serializable: {type(obj)}")

        try:
            with open(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False, default=_serialize)
            _retry_while_locked(lambda: os.replace(tmp_path, path), retry)
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

        if announce:
            logger.info(f"Saved conversation state to {path}")