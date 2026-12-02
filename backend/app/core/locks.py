import uuid
from dataclasses import dataclass
from typing import Protocol


class KeyValueLockBackend(Protocol):
    def set_if_absent(self, key: str, token: str, ttl_seconds: int) -> bool: ...
    def release_if_owner(self, key: str, token: str) -> bool: ...


class InMemoryLockBackend:
    """Deterministic lock backend for unit tests; production uses Redis Lua atomic release."""

    def __init__(self) -> None:
        self._locks: dict[str, str] = {}

    def set_if_absent(self, key: str, token: str, ttl_seconds: int) -> bool:
        _ = ttl_seconds
        if key in self._locks:
            return False
        self._locks[key] = token
        return True

    def release_if_owner(self, key: str, token: str) -> bool:
        if self._locks.get(key) == token:
            del self._locks[key]
            return True
        return False


class RedisLockBackend:
    """Owner-verified distributed lock backed by Redis SET NX EX + Lua compare-and-delete."""

    _RELEASE_LUA = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    else
        return 0
    end
    """

    def __init__(self, redis_client: object) -> None:
        self._redis = redis_client

    def set_if_absent(self, key: str, token: str, ttl_seconds: int) -> bool:
        result = self._redis.set(key, token, nx=True, ex=ttl_seconds)  # type: ignore[attr-defined]
        return bool(result)

    def release_if_owner(self, key: str, token: str) -> bool:
        deleted = self._redis.eval(self._RELEASE_LUA, 1, key, token)  # type: ignore[attr-defined]
        return bool(deleted)


@dataclass(frozen=True)
class LeaseHandle:
    key: str
    owner_token: str


class ConcurrencyCoordinator:
    """Manages OAuth refresh, pipeline ingestion, and Google Sheets spreadsheet/worksheet locks."""

    def __init__(self, backend: KeyValueLockBackend) -> None:
        self._backend = backend

    def acquire(self, key: str, ttl_seconds: int) -> LeaseHandle | None:
        token = str(uuid.uuid4())
        if self._backend.set_if_absent(key, token, ttl_seconds):
            return LeaseHandle(key=key, owner_token=token)
        return None

    def release(self, lease: LeaseHandle) -> bool:
        return self._backend.release_if_owner(lease.key, lease.owner_token)

    @staticmethod
    def oauth_refresh_key(connection_id: uuid.UUID) -> str:
        return f"lock:oauth_refresh:{connection_id}"

    @staticmethod
    def pipeline_ingestion_key(pipeline_id: uuid.UUID) -> str:
        return f"lock:ingestion:pipeline:{pipeline_id}"

    @staticmethod
    def spreadsheet_structural_key(spreadsheet_id: str) -> str:
        return f"lock:gsheets:spreadsheet:{spreadsheet_id.strip()}"

    @staticmethod
    def worksheet_write_key(spreadsheet_id: str, worksheet_name: str) -> str:
        normalized_tab = worksheet_name.strip().lower()
        return f"lock:gsheets:worksheet:{spreadsheet_id.strip()}:{normalized_tab}"
