"""Settings read from the environment (see .env.example)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class ConfigError(Exception):
    pass


def _get(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name, "").strip()
    return value or None


def _cookie_path(env: Mapping[str, str], name: str) -> Path | None:
    raw = _get(env, name)
    if raw is None:
        return None
    path = Path(raw)
    if not path.is_file():
        raise ConfigError(f"{name} points to {raw}, which is not a file")
    return path


def _chat_ids(env: Mapping[str, str]) -> frozenset[int]:
    raw = _get(env, "ALLOWED_CHAT_IDS") or ""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ConfigError("ALLOWED_CHAT_IDS must list at least one chat id")
    try:
        return frozenset(int(p) for p in parts)
    except ValueError:
        raise ConfigError(f"ALLOWED_CHAT_IDS must be comma-separated integers, got {raw!r}") from None


_PROXY_VARS = ("TELEGRAM_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy")


_TELEGRAM_PROXY_SCHEMES = {"http", "socks4", "socks5"}  # what aiogram's proxy connector (python-socks) accepts


def _telegram_proxy(env: Mapping[str, str]) -> str | None:
    """aiogram ignores proxy env vars, so pick one up explicitly (TELEGRAM_PROXY wins)."""
    for name in _PROXY_VARS:
        if value := _get(env, name):
            parsed = urlsplit(value)
            try:
                port = parsed.port
            except ValueError:
                port = None
            if parsed.scheme not in _TELEGRAM_PROXY_SCHEMES or not parsed.hostname or port is None:
                raise ConfigError(
                    f"{name}={value!r} can't be used to reach Telegram; set TELEGRAM_PROXY to an "
                    "http://host:port, socks4://host:port or socks5://host:port URL"
                )
            return value
    return None


@dataclass(frozen=True)
class Settings:
    bot_token: str
    allowed_chat_ids: frozenset[int]
    ig_cookies: Path | None
    x_cookies: Path | None
    max_concurrent_jobs: int = 4
    data_dir: Path = Path("data")
    log_level: str = "INFO"
    telegram_proxy: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        token = _get(env, "BOT_TOKEN")
        if token is None:
            raise ConfigError("BOT_TOKEN is required")

        jobs_raw = _get(env, "MAX_CONCURRENT_JOBS") or "4"
        try:
            jobs = int(jobs_raw)
        except ValueError:
            raise ConfigError(f"MAX_CONCURRENT_JOBS must be an integer, got {jobs_raw!r}") from None
        if jobs < 1:
            raise ConfigError("MAX_CONCURRENT_JOBS must be at least 1")

        return cls(
            bot_token=token,
            allowed_chat_ids=_chat_ids(env),
            ig_cookies=_cookie_path(env, "IG_COOKIES"),
            x_cookies=_cookie_path(env, "X_COOKIES"),
            max_concurrent_jobs=jobs,
            data_dir=Path(_get(env, "DATA_DIR") or "data"),
            log_level=(_get(env, "LOG_LEVEL") or "INFO").upper(),
            telegram_proxy=_telegram_proxy(env),
        )
