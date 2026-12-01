"""Caches the ChargePoint session token between runs, so we don't log in with a password each time."""

import os
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_serializer


class CachedSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    username: str
    coulomb_token: SecretStr
    saved_at: datetime

    @field_serializer("coulomb_token", when_used="json")
    def _reveal_token(self, token: SecretStr) -> str:
        return token.get_secret_value()


def default_cache_path() -> Path:
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache_home / "cpfree" / "session.json"


def load_session(path: Path, username: str) -> SecretStr | None:
    """Return the cached token for `username`, or None if there is no usable one."""
    try:
        cached = CachedSession.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as exc:
        logger.warning("Ignoring unreadable session cache {}: {}", path, exc)
        return None
    if cached.username.casefold() != username.casefold():
        logger.debug("Session cache belongs to another user, ignoring it")
        return None
    return cached.coulomb_token


def save_session(path: Path, username: str, token: str) -> None:
    """Write the token readable by the current user only (0600)."""
    cached = CachedSession(
        username=username, coulomb_token=SecretStr(token), saved_at=datetime.now(UTC)
    )
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(cached.model_dump_json())
        tmp.replace(path)
    except OSError as exc:
        logger.warning("Could not save session cache to {}: {}", path, exc)


def clear_session(path: Path) -> None:
    path.unlink(missing_ok=True)
