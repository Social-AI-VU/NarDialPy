from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import json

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
except Exception:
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

# Reserved keys used internally to persist continuity data alongside regular user-model values.
_KEY_COMPLETED_DIALOGS = "_completed_dialogs"
_KEY_TOPICS_OF_INTEREST = "_topics_of_interest"
_KEY_LAST_UPDATED = "_last_updated"


class UserModel:
    """
    Minimal dict-like proxy that routes CRUD operations to a Redis datastore.
    It keeps a small in-memory cache (snapshot) to retain compatibility with code expecting a mapping.

    Behavior:
    - If the SIC Redis client is available, connect to the default RedisDatastore, unless
      ``use_redis_datastore`` is False or connecting already failed in this process.
    - If no datastore can be used, remain in pure in-memory mode.
    """

    def __init__(self, *, participant_id: Optional[str] = None, use_redis_datastore: bool = True):
        global _datastore_failed
        self._cache: Dict[str, Any] = {}
        self._pid = participant_id
        self._datastore = None

        # Attempt to create a default RedisDatastore.
        if use_redis_datastore and not _datastore_failed and _HAS_REDIS_DS and RedisDatastoreConf and RedisDatastore:
            try:
                conf = RedisDatastoreConf(
                    host="127.0.0.1",
                    port=6379,
                    password="changemeplease",
                    namespace="usermodel",
                    version="v1",
                    developer_id=0,
                )
                self._datastore = RedisDatastore(conf=conf)
            except Exception as e:
                # If any error occurs, fall back to in-memory only.
                self._datastore = None
                _datastore_failed = True
                print(f"[WARN] No Redis datastore, so the user model is only kept in memory. "
                      f"Not trying again until the program restarts. ({e})")

    def set_participant(self, participant_id: Optional[str]):
        self._pid = participant_id
        if self._datastore and self._pid:
            try:
                self._ensure_loaded()
            except Exception:
                pass

    def _ensure_loaded(self) -> None:
        # If we have a datastore and a participant id, try to load the full user model from Redis.
        if not self._datastore or not self._pid or not GetScopedRecordRequest:
            return
        try:
            resp = self._datastore.request(GetScopedRecordRequest(scope_id=self._pid))
            keyvalues = getattr(resp, "keyvalues", None)
            if isinstance(keyvalues, dict):
                self._cache = {
                    k: self._decode_value(v)
                    for k, v in keyvalues.items()
                }
        except Exception:
            # On any failure, silently keep the current cache (fallback behavior)
            return

    @staticmethod
    def _encode_value(value: Any) -> Any:
        """
        Redis hash fields accept scalar values.
        Encode complex Python values as tagged JSON strings.
        """
        if isinstance(value, (str, int, float)) or value is None:
            return value
        if isinstance(value, bool):
            # bool is a subclass of int; keep string form explicit.
            return "true" if value else "false"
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
        """Persist all continuity fields (completed_dialogs, topics, metadata) in one write."""
        self.update({
            _KEY_COMPLETED_DIALOGS: list(completed_dialogs),
            _KEY_TOPICS_OF_INTEREST: list(topics_of_interest),
            _KEY_LAST_UPDATED: datetime.now(timezone.utc).isoformat(),
        })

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
        # write-through to datastore when available, otherwise update local cache
        if self._datastore and self._pid and SetScopedKeyValuesRequest:
            try:
                kv = {key: self._encode_value(value)}
                self._datastore.request(SetScopedKeyValuesRequest(scope_id=self._pid, keyvalues=kv))
                # On success or failure, update cache as best-effort
                self._cache[key] = value
            except Exception:
                self._cache[key] = value
        else:
            self._cache[key] = value

    def update(self, mapping: Optional[Dict[str, Any]] = None, **kwargs) -> None:
        items = dict(mapping or {})
        items.update(kwargs)
        if not items:
            return
        if self._datastore and self._pid and SetScopedKeyValuesRequest:
            try:
                encoded_items = {
                    k: self._encode_value(v)
                    for k, v in items.items()
                }
                self._datastore.request(SetScopedKeyValuesRequest(scope_id=self._pid, keyvalues=encoded_items))
                self._cache.update(items)
            except Exception:
                self._cache.update(items)
        else:
            self._cache.update(items)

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
        if self._datastore and self._pid and DeleteScopedKeyValuesRequest:
            try:
                self._datastore.request(DeleteScopedKeyValuesRequest(scope_id=self._pid, keys=[key]))
                self._cache.pop(key, None)
            except Exception:
                self._cache.pop(key, None)
        else:
            self._cache.pop(key, None)

    def clear_remote(self) -> None:
        # Delete the entire user from datastore if available
        if self._datastore and self._pid and DeleteScopedRecordRequest:
            try:
                self._datastore.request(DeleteScopedRecordRequest(scope_id=self._pid))
                self._cache.clear()
            except Exception:
                pass
        else:
            self._cache.clear()

    def __iter__(self):
        self._ensure_loaded()
        return iter(self._cache)

    def __len__(self):
        self._ensure_loaded()
        return len(self._cache)

    def __repr__(self):
        return f"UserModel(pid={self._pid}, cache={self._cache})"
