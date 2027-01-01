from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import json
import logging

from nardial.redis_settings import redis_settings

logger = logging.getLogger(__name__)

# Attempt to import the SIC Redis datastore message classes and client used by the demo.
# The proxy will hide these details and gracefully fall back to in-memory behavior when unavailable.
try:
    from sic_framework.services.datastore.redis_datastore import (
        SetScopedKeyValuesRequest,
        GetScopedRecordRequest,
        DeleteScopedKeyValuesRequest,
        DeleteScopedRecordRequest,
        ScopedKeyValuesMessage,
        SICSuccessMessage,
        RedisDatastoreConf,
        RedisDatastore,
    )
    _HAS_REDIS_DS = True
    _import_error = None
except Exception as e:
    _import_error = e
    SetScopedKeyValuesRequest = None
    GetScopedRecordRequest = None
    DeleteScopedKeyValuesRequest = None
    DeleteScopedRecordRequest = None
    ScopedKeyValuesMessage = None
    SICSuccessMessage = None
    RedisDatastoreConf = None
    RedisDatastore = None
    _HAS_REDIS_DS = False

# Set after the first failed connection, so later sessions in this process do not wait for the
# connection timeout (30 s when the datastore component is not running) again.
_datastore_failed = False

# Seconds to wait for the datastore's reply. SIC's datastore component sends no reply when Redis
# reports an error, so every failed read or write takes this long.
_REQUEST_TIMEOUT = 5.0

# Reserved keys used internally to persist continuity data alongside regular user-model values.
_KEY_COMPLETED_DIALOGS = "_completed_dialogs"
_KEY_TOPICS_OF_INTEREST = "_topics_of_interest"
_KEY_LAST_UPDATED = "_last_updated"
_CONTINUITY_KEYS = (_KEY_COMPLETED_DIALOGS, _KEY_TOPICS_OF_INTEREST, _KEY_LAST_UPDATED)


def variables_only(values: Dict[str, Any]) -> Dict[str, Any]:
    """The participant's variables in ``values``, without the continuity fields stored next to them."""
    return {k: v for k, v in values.items() if k not in _CONTINUITY_KEYS}


class UserModel:
    """
    Minimal dict-like proxy that routes CRUD operations to a Redis datastore.
    It keeps a small in-memory cache (snapshot) to retain compatibility with code expecting a mapping.

    Behavior:
    - Connect to the default RedisDatastore, unless ``use_redis_datastore`` is False or connecting
      already failed in this process.
    - If no datastore can be used, print a warning and keep everything in memory. With
      ``require_redis_datastore`` raise a RuntimeError instead, also when the participant's data
      cannot be read or saved at the start.
    - A read or write that fails later prints a warning. Values that could not be saved stay in
      memory and are sent again with the next write.
    """

    def __init__(self, *, participant_id: Optional[str] = None, use_redis_datastore: bool = True,
                 require_redis_datastore: bool = False):
        self._cache: Dict[str, Any] = {}
        self._pid = participant_id
        self._datastore = None
        # Values the datastore does not have yet, because writing them failed.
        self._unsaved: Dict[str, Any] = {}
        # True after a failed request, until a write succeeds. Reads then only use the cache, so the
        # conversation does not wait for the timeout at every variable lookup.
        self._failing = False
        # Whether the participant's first read succeeded; None before it (see save_continuity()).
        self._first_read_ok: Optional[bool] = None

        if require_redis_datastore and not use_redis_datastore:
            raise ValueError("require_redis_datastore=True cannot be combined with use_redis_datastore=False")
        if use_redis_datastore:
            self._connect(required=require_redis_datastore)
        if require_redis_datastore and self._pid:
            self._check_datastore()

    def _connect(self, required: bool) -> None:
        """Connect to the default RedisDatastore. If that fails, raise when ``required``, else warn."""
        global _datastore_failed
        if _datastore_failed and not required:
            return
        try:
            if not _HAS_REDIS_DS:
                raise RuntimeError(f"SIC's Redis datastore could not be imported: {_import_error}")
            conf = RedisDatastoreConf(
                **redis_settings(),
                namespace="usermodel",
                version="v1",
                developer_id=0,
            )
            self._datastore = RedisDatastore(conf=conf)
            _datastore_failed = False
        except Exception as e:
            _datastore_failed = True
            if required:
                raise RuntimeError(f"The Redis datastore is required but not available: {e}") from e
            logger.warning(f"No Redis datastore, so the user model is only kept in memory. "
                           f"Not trying again until the program restarts. ({e})")

    def _check_datastore(self) -> None:
        """Raise a RuntimeError unless the participant's data can be read from and saved to the datastore."""
        self._ensure_loaded()
        if not self._failing:
            self[_KEY_LAST_UPDATED] = datetime.now(timezone.utc).isoformat()
        if self._failing:
            raise RuntimeError("The Redis datastore is required, but the user model could not be read or saved "
                               "(see the warning above).")

    def set_participant(self, participant_id: Optional[str]):
        if participant_id != self._pid:
            self._unsaved = {}
            self._failing = False
            self._first_read_ok = None
        self._pid = participant_id
        self._ensure_loaded()

    def _request(self, request) -> Any:
        return self._datastore.request(request, timeout=_REQUEST_TIMEOUT)

    def _ensure_loaded(self) -> None:
        # If we have a datastore and a participant id, try to load the full user model from Redis.
        if not self._datastore or not self._pid or self._failing:
            return
        try:
            keyvalues = self._request(GetScopedRecordRequest(scope_id=self._pid)).keyvalues
            self._cache = {k: self._decode_value(v) for k, v in keyvalues.items()}
            self._cache.update(self._unsaved)
            if self._first_read_ok is None:
                self._first_read_ok = True
        except Exception as e:
            self._failing = True
            if self._first_read_ok is None:
                self._first_read_ok = False
            logger.warning(f"Could not read the user model from the Redis datastore; "
                           f"continuing with the values in memory. ({e})")

    @staticmethod
    def _encode_value(value: Any) -> Any:
        """
        Redis hash fields accept scalar values.
        Encode complex Python values as tagged JSON strings.
        """
        # bool is a subclass of int, but Redis does not accept it (nor None).
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            return value
        try:
            return "__json__:" + json.dumps(value, ensure_ascii=False)
        except Exception:
            # Last-resort fallback keeps write path robust.
            return str(value)

    @staticmethod
    def _decode_value(value: Any) -> Any:
        """
        Decode values previously encoded by _encode_value.
        """
        if isinstance(value, str) and value.startswith("__json__:"):
            raw = value[len("__json__:"):]
            try:
                return json.loads(raw)
            except Exception:
                return value
        return value

    # ---- continuity helpers (completed_dialogs, topics_of_interest, metadata) ----

    def get_completed_dialogs(self) -> List[str]:
        """Return the list of completed dialog IDs stored for this participant."""
        self._ensure_loaded()
        return list(self._cache.get(_KEY_COMPLETED_DIALOGS) or [])

    def set_completed_dialogs(self, dialog_ids: List[str]) -> None:
        """Persist the completed dialog IDs for this participant."""
        self[_KEY_COMPLETED_DIALOGS] = list(dialog_ids)

    def get_topics_of_interest(self) -> List[str]:
        """Return the list of topics of interest stored for this participant."""
        self._ensure_loaded()
        return list(self._cache.get(_KEY_TOPICS_OF_INTEREST) or [])

    def set_topics_of_interest(self, topics: List[str]) -> None:
        """Persist the topics of interest for this participant."""
        self[_KEY_TOPICS_OF_INTEREST] = list(topics)

    def save_continuity(self, completed_dialogs: List[str], topics_of_interest: List[str]) -> None:
        """Persist all continuity fields (completed_dialogs, topics, metadata) in one write.

        When the participant's first read failed, the given lists lack what earlier sessions stored.
        The stored lists are then read again and added to, or left as they are if that fails too.
        """
        if self._datastore and self._pid and not self._first_read_ok:
            self._failing = False  # try reading again
            self._ensure_loaded()
            if self._failing:
                logger.warning("Completed dialogs and topics of interest are not saved to the Redis datastore, "
                               "because the ones from earlier sessions could not be read and would be overwritten.")
                return
            completed_dialogs = list(dict.fromkeys(
                [*(self._cache.get(_KEY_COMPLETED_DIALOGS) or []), *completed_dialogs]))
            topics_of_interest = list(dict.fromkeys(
                [*(self._cache.get(_KEY_TOPICS_OF_INTEREST) or []), *topics_of_interest]))
        self.update({
            _KEY_COMPLETED_DIALOGS: list(completed_dialogs),
            _KEY_TOPICS_OF_INTEREST: list(topics_of_interest),
            _KEY_LAST_UPDATED: datetime.now(timezone.utc).isoformat(),
        })

    # ---- replacing everything that is stored, for a participant who starts over ----

    @property
    def has_datastore(self) -> bool:
        """Whether the values are stored in the Redis datastore, and not only in memory."""
        return self._datastore is not None

    def restore_variables(self, variables: Dict[str, Any]) -> None:
        """Put variables of earlier sessions in memory, without sending them to the datastore."""
        self._cache.update(variables)

    def stored_values(self) -> Dict[str, Any]:
        """Everything stored for this participant. Unlike `as_dict()`, raises when it cannot be read."""
        if not self._datastore or not self._pid:
            return dict(self._cache)
        try:
            keyvalues = self._request(GetScopedRecordRequest(scope_id=self._pid)).keyvalues
        except Exception as e:
            raise RuntimeError(f"Could not read the user model from the Redis datastore: {e}") from e
        return {k: self._decode_value(v) for k, v in keyvalues.items()}

    def replace_all(self, variables: Dict[str, Any], completed_dialogs: List[str],
                    topics_of_interest: List[str]) -> None:
        """Replace everything stored for this participant; what is not given here is removed.

        Raises a RuntimeError when the datastore could not be changed, or still has old values after it.
        """
        values = {
            **variables_only(variables),
            _KEY_COMPLETED_DIALOGS: list(completed_dialogs),
            _KEY_TOPICS_OF_INTEREST: list(topics_of_interest),
            _KEY_LAST_UPDATED: datetime.now(timezone.utc).isoformat(),
        }
        if self._datastore and self._pid:
            old_keys = [k for k in self.stored_values() if k not in values]
            try:
                if old_keys:
                    self._request(DeleteScopedKeyValuesRequest(scope_id=self._pid, keys=old_keys))
                self._request(SetScopedKeyValuesRequest(
                    scope_id=self._pid, keyvalues={k: self._encode_value(v) for k, v in values.items()}))
            except Exception as e:
                raise RuntimeError(f"Could not replace the user model in the Redis datastore: {e}") from e
            left = [k for k in self.stored_values() if k not in values]
            if left:
                raise RuntimeError(f"The Redis datastore still has old values: {', '.join(map(str, left))}")
            self._first_read_ok = True
        self._cache = values
        self._unsaved = {}
        self._failing = False

    # Mapping protocol
    def __getitem__(self, key: str) -> Any:
        if key in self._cache:
            return self._cache[key]
        # try to refresh from datastore once
        self._ensure_loaded()
        return self._cache[key]

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self.__getitem__(key)
        except Exception:
            return default

    def __setitem__(self, key: str, value: Any) -> None:
        self.update({key: value})

    def update(self, mapping: Optional[Dict[str, Any]] = None, **kwargs) -> None:
        items = dict(mapping or {})
        items.update(kwargs)
        if not items:
            return
        self._cache.update(items)
        if not self._datastore or not self._pid:
            return
        # Write through to the datastore, together with what could not be saved before.
        self._unsaved.update(items)
        encoded_items = {k: self._encode_value(v) for k, v in self._unsaved.items()}
        try:
            self._request(SetScopedKeyValuesRequest(scope_id=self._pid, keyvalues=encoded_items))
        except Exception as e:
            self._failing = True
            logger.warning(f"Could not save to the Redis datastore: {', '.join(map(str, self._unsaved))}. "
                           f"Only kept in memory until a next save succeeds. ({e})")
            return
        if self._failing:
            logger.info("The Redis datastore works again; the values that were not saved are saved now.")
        self._unsaved = {}
        self._failing = False

    def keys(self):
        self._ensure_loaded()
        return self._cache.keys()

    def items(self):
        self._ensure_loaded()
        return self._cache.items()

    def as_dict(self) -> Dict[str, Any]:
        self._ensure_loaded()
        return dict(self._cache)

    def __delitem__(self, key: str) -> None:
        self._cache.pop(key, None)
        self._unsaved.pop(key, None)
        if self._datastore and self._pid:
            try:
                self._request(DeleteScopedKeyValuesRequest(scope_id=self._pid, keys=[key]))
            except Exception as e:
                logger.warning(f"Could not delete {key} from the Redis datastore. ({e})")

    def clear_remote(self) -> None:
        # Delete the entire user from datastore if available
        if self._datastore and self._pid:
            try:
                self._request(DeleteScopedRecordRequest(scope_id=self._pid))
            except Exception as e:
                logger.warning(f"Could not delete the user model from the Redis datastore. ({e})")
                return
        self._cache.clear()
        self._unsaved.clear()

    def __iter__(self):
        self._ensure_loaded()
        return iter(self._cache)

    def __len__(self):
        self._ensure_loaded()
        return len(self._cache)

    def __repr__(self):
        return f"UserModel(pid={self._pid}, cache={self._cache})"
