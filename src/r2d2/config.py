"""Settings read from the environment (see .env.example)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import SplitResult, urlsplit, urlunsplit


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


_TELEGRAM_PROXY_VARS = (
    "TELEGRAM_PROXY", "PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy",
)

# Understood by every client the bot uses: aiogram, httpx, gallery-dl (requests + PySocks) and yt-dlp.
_PROXY_SCHEMES = {"http", "socks5", "socks5h"}
# What aiogram's proxy connector (python-socks) accepts; socks5h is mapped to socks5 below.
_TELEGRAM_PROXY_SCHEMES = {"http", "socks4", "socks5", "socks5h"}


def _parse_proxy(value: str, schemes: set[str]) -> SplitResult | None:
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        port = None
    if parsed.scheme.lower() not in schemes or not parsed.hostname or port is None:
        return None
    return parsed


def _proxy(env: Mapping[str, str]) -> str | None:
    """PROXY: one proxy for everything (Telegram, X/Instagram fetching, media downloads)."""
    value = _get(env, "PROXY")
    if value is not None and _parse_proxy(value, _PROXY_SCHEMES) is None:
        raise ConfigError(
            f"PROXY={value!r} isn't a usable proxy; use socks5://host:port, socks5h://host:port or "
            "http://host:port (put user:password@ before the host if it needs a login)"
        )
    return value


def redact_proxy(url: str) -> str:
    """The proxy URL without its login, for logs."""
    parsed = urlsplit(url)
    return urlunsplit(parsed._replace(netloc=f"{parsed.hostname}:{parsed.port}"))


def _telegram_proxy(env: Mapping[str, str]) -> str | None:
    """aiogram ignores proxy env vars, so pick one up explicitly (TELEGRAM_PROXY, then PROXY, then the usual)."""
    for name in _TELEGRAM_PROXY_VARS:
        if value := _get(env, name):
            parsed = _parse_proxy(value, _TELEGRAM_PROXY_SCHEMES)
            if parsed is None:
                raise ConfigError(
                    f"{name}={value!r} can't be used to reach Telegram; set TELEGRAM_PROXY to an "
                    "http://host:port, socks4://host:port or socks5://host:port URL"
                )
            if parsed.scheme.lower() == "socks5h":
                # aiogram always lets the proxy resolve names, which is what socks5h means
                return urlunsplit(parsed._replace(scheme="socks5"))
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
    proxy: str | None = None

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

        proxy = _proxy(env)
        return cls(
            bot_token=token,
            allowed_chat_ids=_chat_ids(env),
            ig_cookies=_cookie_path(env, "IG_COOKIES"),
            x_cookies=_cookie_path(env, "X_COOKIES"),
            max_concurrent_jobs=jobs,
            data_dir=Path(_get(env, "DATA_DIR") or "data"),
            log_level=(_get(env, "LOG_LEVEL") or "INFO").upper(),
            telegram_proxy=_telegram_proxy(env),
            proxy=proxy,
        )
