from pathlib import Path

import pytest

from r2d2.config import ConfigError, Settings
from r2d2.errors import NoMedia, NotFound
from r2d2.models import Link, Site

BASE = {"BOT_TOKEN": "123:abc", "ALLOWED_CHAT_IDS": "-1001234567890, -42"}


def test_parses_required_and_defaults():
    s = Settings.from_env(BASE)
    assert s.bot_token == "123:abc"
    assert s.allowed_chat_ids == frozenset({-1001234567890, -42})
    assert s.ig_cookies is None and s.x_cookies is None
    assert s.max_concurrent_jobs == 4 and s.data_dir == Path("data") and s.log_level == "INFO"


def test_optional_values_override_defaults(tmp_path):
    s = Settings.from_env({**BASE, "MAX_CONCURRENT_JOBS": "2", "DATA_DIR": str(tmp_path), "LOG_LEVEL": "debug"})
    assert s.max_concurrent_jobs == 2 and s.data_dir == tmp_path and s.log_level == "DEBUG"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"BOT_TOKEN": "x"},
        {**BASE, "BOT_TOKEN": ""},
        {**BASE, "ALLOWED_CHAT_IDS": ""},
        {**BASE, "ALLOWED_CHAT_IDS": "abc"},
        {**BASE, "ALLOWED_CHAT_IDS": " , "},
        {**BASE, "MAX_CONCURRENT_JOBS": "0"},
    ],
)
def test_rejects_missing_token_or_allowlist(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_cookie_path_must_exist(tmp_path):
    with pytest.raises(ConfigError):
        Settings.from_env({**BASE, "IG_COOKIES": str(tmp_path / "nope.txt")})
    f = tmp_path / "ig.txt"
    f.write_text("# Netscape HTTP Cookie File\n")
    assert Settings.from_env({**BASE, "IG_COOKIES": str(f)}).ig_cookies == f
    assert Settings.from_env({**BASE, "X_COOKIES": str(f)}).x_cookies == f


def test_link_key():
    assert Link(Site.X, "123", "https://x.com/i/status/123").key == "x:123"


def test_error_copy():
    assert NotFound.user_message == "Couldn't open that post — it may be private or deleted."
    assert NoMedia.user_message is None


@pytest.mark.parametrize(
    "extra,expected",
    [
        ({}, None),
        ({"HTTPS_PROXY": "http://127.0.0.1:2080"}, "http://127.0.0.1:2080"),
        ({"https_proxy": "http://127.0.0.1:2081"}, "http://127.0.0.1:2081"),
        ({"ALL_PROXY": "socks5://127.0.0.1:1080"}, "socks5://127.0.0.1:1080"),
        # aiogram always resolves names on the proxy, so socks5h is plain socks5 for it
        ({"ALL_PROXY": "socks5h://127.0.0.1:1080"}, "socks5://127.0.0.1:1080"),
        ({"HTTPS_PROXY": "http://env:1", "TELEGRAM_PROXY": "socks5://tg:2"}, "socks5://tg:2"),
    ],
)
def test_telegram_proxy_from_env(extra, expected):
    assert Settings.from_env({**BASE, **extra}).telegram_proxy == expected


@pytest.mark.parametrize(
    "extra",
    [
        {"ALL_PROXY": "socks4a://127.0.0.1:1080"},
        {"HTTPS_PROXY": "https://proxy.example:443"},
        {"HTTPS_PROXY": "http://proxy.example"},
        {"TELEGRAM_PROXY": "ftp://proxy.example:21"},
    ],
)
def test_unusable_telegram_proxy_is_config_error(extra):
    with pytest.raises(ConfigError, match="TELEGRAM_PROXY"):
        Settings.from_env({**BASE, **extra})


def test_explicit_telegram_proxy_overrides_unusable_env():
    s = Settings.from_env({**BASE, "ALL_PROXY": "https://h:1", "TELEGRAM_PROXY": "socks5://127.0.0.1:1080"})
    assert s.telegram_proxy == "socks5://127.0.0.1:1080"


def test_env_example_loads_once_token_is_filled_in():
    """Following the README in order (copy .env.example, set BOT_TOKEN) must not fail on startup."""
    example = Path(__file__).parent.parent / ".env.example"
    env = {}
    for line in example.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    env["BOT_TOKEN"] = "123:abc"
    assert Settings.from_env(env).allowed_chat_ids


def test_proxy_defaults_to_none():
    assert Settings.from_env(BASE).proxy is None


@pytest.mark.parametrize(
    "value,telegram",
    [
        ("socks5://127.0.0.1:1080", "socks5://127.0.0.1:1080"),
        ("socks5://user:p%40ss@proxy.example:1080", "socks5://user:p%40ss@proxy.example:1080"),
        ("socks5h://127.0.0.1:1080", "socks5://127.0.0.1:1080"),
        ("socks5h://user:pw@127.0.0.1:1080", "socks5://user:pw@127.0.0.1:1080"),
        ("http://127.0.0.1:2080", "http://127.0.0.1:2080"),
    ],
)
def test_proxy_routes_everything(value, telegram):
    s = Settings.from_env({**BASE, "PROXY": value, "HTTPS_PROXY": "http://env:1"})
    assert s.proxy == value  # downloads keep socks5h (names resolved by the proxy)
    assert s.telegram_proxy == telegram


def test_telegram_proxy_overrides_proxy_for_telegram_only():
    s = Settings.from_env({**BASE, "PROXY": "socks5://all:1080", "TELEGRAM_PROXY": "http://tg:8080"})
    assert (s.proxy, s.telegram_proxy) == ("socks5://all:1080", "http://tg:8080")


@pytest.mark.parametrize(
    "value",
    ["socks5://127.0.0.1", "https://proxy.example:443", "socks4://127.0.0.1:1080", "127.0.0.1:1080", "socks5://:1080"],
)
def test_unusable_proxy_is_config_error(value):
    with pytest.raises(ConfigError, match=r"^PROXY="):
        Settings.from_env({**BASE, "PROXY": value})


@pytest.mark.parametrize(
    "url,shown",
    [
        ("socks5h://user:secret@proxy.example:1080", "socks5h://proxy.example:1080"),
        ("http://127.0.0.1:2080", "http://127.0.0.1:2080"),
    ],
)
def test_redact_proxy_hides_login(url, shown):
    from r2d2.config import redact_proxy

    assert redact_proxy(url) == shown
