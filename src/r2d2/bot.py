"""aiogram wiring: only allow-listed groups, one task per link, nothing else."""

from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import Message

from r2d2.cache import FileCache
from r2d2.config import Settings, redact_proxy
from r2d2.download import make_client
from r2d2.extractors import ExtractContext
from r2d2.extractors.gallerydl import configure_gallerydl
from r2d2.jobs import JobRunner
from r2d2.links import find_links
from r2d2.models import Link

log = logging.getLogger(__name__)

GROUP_TYPES = {"group", "supergroup"}


class AccessGate:
    """Allow-listed chats only; every other chat is logged once so the owner can find its id."""

    def __init__(self, allowed: frozenset[int]):
        self.allowed = allowed
        self._reported: set[int] = set()

    def allows(self, chat_id: int, title: str | None) -> bool:
        if chat_id in self.allowed:
            return True
        if chat_id not in self._reported:
            self._reported.add(chat_id)
            log.warning("not in ALLOWED_CHAT_IDS: %s '%s'", chat_id, title or "")
        return False


def links_from_message(message: Message) -> list[Link]:
    text = message.text or message.caption or ""
    entities = message.entities or message.caption_entities or []
    hidden = [e.url for e in entities if e.type == "text_link" and e.url]
    return find_links(text, hidden)


TELEGRAM_TIMEOUT = 300  # seconds per Bot API request; uploads of up to 50 MB per file need it


def make_bot(settings: Settings) -> Bot:
    session = AiohttpSession(proxy=settings.telegram_proxy, timeout=TELEGRAM_TIMEOUT)
    return Bot(settings.bot_token, session=session)


def build_dispatcher(gate: AccessGate, runner: JobRunner) -> Dispatcher:
    router = Router(name="links")
    running: set[asyncio.Task] = set()

    @router.message(F.chat.type.in_(GROUP_TYPES))
    async def on_group_message(message: Message) -> None:
        if not gate.allows(message.chat.id, message.chat.title):
            return
        links = links_from_message(message)
        if not links:
            return
        thread_id = message.message_thread_id if message.is_topic_message else None
        for link in links:
            task = asyncio.create_task(runner.handle(link, message.chat.id, message.message_id, thread_id))
            running.add(task)
            task.add_done_callback(running.discard)

    dp = Dispatcher()
    dp.include_router(router)
    return dp


async def main() -> None:
    settings = Settings.from_env(os.environ)
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "aiogram.event"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    configure_gallerydl(settings.ig_cookies, settings.x_cookies, settings.proxy)
    client = make_client(settings.proxy)
    bot = make_bot(settings)
    runner = JobRunner(
        bot=bot,
        cache=FileCache(settings.data_dir / "cache.sqlite3"),
        ctx=ExtractContext(client, settings.ig_cookies, settings.x_cookies, settings.proxy),
        max_jobs=settings.max_concurrent_jobs,
    )
    dp = build_dispatcher(AccessGate(settings.allowed_chat_ids), runner)

    log.info("serving chats: %s", ", ".join(str(c) for c in sorted(settings.allowed_chat_ids)))
    if settings.telegram_proxy:
        log.info("reaching Telegram through proxy %s", redact_proxy(settings.telegram_proxy))
    if settings.proxy:
        log.info("fetching posts and media through proxy %s", redact_proxy(settings.proxy))
    if settings.ig_cookies is None:
        log.warning("IG_COOKIES is not set: Instagram photo posts will fail, reels still work")
    try:
        await dp.start_polling(bot, allowed_updates=["message"])
    finally:
        await client.aclose()
