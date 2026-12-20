import asyncio
import logging
import os
import subprocess
import sys
from datetime import datetime

import pytest
from aiogram.types import Chat, Message, MessageEntity, Update, User

from r2d2.bot import AccessGate, build_dispatcher, links_from_message


def msg(chat_id=-100, chat_type="supergroup", **kw):
    return Message(message_id=1, date=datetime.now(), chat=Chat(id=chat_id, type=chat_type, title="Mine"), **kw)


def test_gate_allows_listed_and_warns_once(caplog):
    caplog.set_level(logging.WARNING)
    g = AccessGate(frozenset({-100}))
    assert g.allows(-100, "Mine")
    assert not g.allows(-5, "Other") and not g.allows(-5, "Other")
    assert [r.getMessage() for r in caplog.records] == ["not in ALLOWED_CHAT_IDS: -5 'Other'"]


def test_links_from_text_caption_and_text_links():
    m = msg(
        caption="see https://x.com/a/status/111111",
        caption_entities=[
            MessageEntity(type="text_link", offset=0, length=3, url="https://www.instagram.com/p/AAAAAAA/")
        ],
    )
    assert [link.key for link in links_from_message(m)] == ["x:111111", "instagram:AAAAAAA"]


def test_links_from_plain_text():
    assert [link.key for link in links_from_message(msg(text="https://instagram.com/reel/BBBBBBB/"))] == [
        "instagram:BBBBBBB"
    ]
    assert links_from_message(msg(text="no links here")) == []


class FakeRunner:
    def __init__(self):
        self.calls = []

    async def handle(self, link, chat_id, reply_to, thread_id=None):
        self.calls.append((link.key, chat_id, reply_to, thread_id))


async def feed(dp, message):
    from aiogram import Bot

    bot = Bot("123456:" + "A" * 35)
    try:
        await dp.feed_update(bot, Update(update_id=1, message=message))
        await asyncio.sleep(0)  # let spawned link tasks run
        await asyncio.sleep(0)
    finally:
        await bot.session.close()


async def test_dispatcher_serves_allowed_group_only():
    runner = FakeRunner()
    dp = build_dispatcher(AccessGate(frozenset({-100})), runner)
    user = User(id=5, is_bot=False, first_name="u")
    await feed(dp, msg(text="https://x.com/a/status/111111 https://x.com/a/status/222222", from_user=user))
    await feed(dp, msg(chat_id=-999, text="https://x.com/a/status/333333", from_user=user))
    await feed(dp, msg(chat_id=5, chat_type="private", text="https://x.com/a/status/444444", from_user=user))
    assert runner.calls == [("x:111111", -100, 1, None), ("x:222222", -100, 1, None)]


async def test_dispatcher_passes_topic_thread():
    runner = FakeRunner()
    dp = build_dispatcher(AccessGate(frozenset({-100})), runner)
    m = msg(text="https://x.com/a/status/111111", message_thread_id=9, is_topic_message=True)
    await feed(dp, m)
    assert runner.calls == [("x:111111", -100, 1, 9)]


def test_main_exits_on_bad_config():
    env = {**os.environ, "BOT_TOKEN": "", "ALLOWED_CHAT_IDS": ""}
    r = subprocess.run([sys.executable, "-m", "r2d2"], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 2 and "config error" in r.stderr


def test_rejected_token_is_config_error(monkeypatch, capsys):
    from aiogram.exceptions import TelegramUnauthorizedError
    from aiogram.methods import GetMe

    import r2d2.__main__ as entry

    async def rejected():
        raise TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")

    monkeypatch.setattr(entry, "main", rejected)
    with pytest.raises(SystemExit) as exit_info:
        entry.run()
    assert exit_info.value.code == 2
    assert "config error: Telegram rejected BOT_TOKEN" in capsys.readouterr().err


async def test_make_bot_uses_proxy():
    from r2d2.bot import make_bot
    from r2d2.config import Settings

    base = {"BOT_TOKEN": "123456:" + "A" * 35, "ALLOWED_CHAT_IDS": "-1"}
    proxied = make_bot(Settings.from_env({**base, "HTTPS_PROXY": "http://127.0.0.1:2080"}))
    direct = make_bot(Settings.from_env(base))
    try:
        assert proxied.session.proxy == "http://127.0.0.1:2080"
        assert direct.session.proxy is None
        # uploads of up to 50 MB (or albums of several) need far more than aiogram's 60 s default
        assert proxied.session.timeout == direct.session.timeout == 300
    finally:
        await proxied.session.close()
        await direct.session.close()


async def test_telegram_goes_through_socks_proxy(socks_proxy):
    from r2d2.bot import make_bot
    from r2d2.config import Settings

    env = {"BOT_TOKEN": "123456:" + "A" * 35, "ALLOWED_CHAT_IDS": "-1", "PROXY": socks_proxy.url("socks5h")}
    bot = make_bot(Settings.from_env(env))
    try:
        session = await bot.session.create_session()
        async with session.get("http://tg.example/") as response:
            assert await response.text() == "ok"
    finally:
        await bot.session.close()
    assert socks_proxy.seen == [("tg.example", 80)]  # name resolved by the proxy, not locally
