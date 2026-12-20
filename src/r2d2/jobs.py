"""One job per link: cache → extract → download → prepare → send → cache, with friendly errors."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ReplyParameters
from aiogram.utils.chat_action import ChatActionSender

from r2d2.cache import FileCache
from r2d2.caption import build_caption
from r2d2.download import download_items
from r2d2.errors import GENERIC_FAILURE, BotError, ExtractError
from r2d2.extractors import ExtractContext, extract
from r2d2.media import prepare
from r2d2.models import Link, LocalMedia, MediaKind
from r2d2.sender import SendOp, execute, plan_sends

log = logging.getLogger(__name__)


def upload_action(media: list[LocalMedia]) -> str:
    """The chat status shown while sending: "sending video…", "sending photo…" or "sending file…"."""
    if any(m.kind in (MediaKind.VIDEO, MediaKind.GIF) for m in media):
        return "upload_video"
    if all(m.as_document for m in media):
        return "upload_document"
    return "upload_photo"


class JobRunner:
    def __init__(
        self,
        *,
        bot,
        cache: FileCache,
        ctx: ExtractContext,
        max_jobs: int,
        extract=extract,
        download=download_items,
        prepare=prepare,
        send=execute,
    ):
        self.bot, self.cache, self.ctx = bot, cache, ctx
        self._extract, self._download, self._prepare, self._send = extract, download, prepare, send
        self._slots = asyncio.Semaphore(max_jobs)
        # key -> future resolving to None (sent and cached) or the BotError the job ended with
        self._inflight: dict[str, asyncio.Future[BotError | None]] = {}

    async def handle(self, link: Link, chat_id: int, reply_to: int, thread_id: int | None = None) -> None:
        """Reply to ``reply_to`` with the post behind ``link``. Never raises."""
        try:
            await self._handle(link, chat_id, reply_to, thread_id)
        except BotError as exc:
            log.info("%s: %s: %s", link.key, exc.__class__.__name__, exc)
            if exc.user_message:
                await self._reply(chat_id, reply_to, thread_id, exc.user_message)
        except Exception:
            log.exception("%s: unexpected failure", link.key)
            await self._reply(chat_id, reply_to, thread_id, GENERIC_FAILURE)

    async def _handle(self, link: Link, chat_id: int, reply_to: int, thread_id: int | None) -> None:
        while True:
            if await self._send_cached(link, chat_id, reply_to, thread_id):
                return
            waiter = self._inflight.get(link.key)
            if waiter is None:
                break
            error = await waiter  # same link already running: share its outcome
            if error is not None:
                raise error

        done: asyncio.Future[BotError | None] = asyncio.get_running_loop().create_future()
        self._inflight[link.key] = done
        outcome: BotError | None = None
        try:
            await self._run(link, chat_id, reply_to, thread_id)
        except BotError as exc:
            outcome = exc
            raise
        except Exception as exc:
            outcome = ExtractError(f"{exc!r}")
            raise
        finally:
            del self._inflight[link.key]
            done.set_result(outcome)

    async def _send_cached(self, link: Link, chat_id: int, reply_to: int, thread_id: int | None) -> bool:
        cached = await self.cache.get(link.key)
        if cached is None:
            return False
        try:
            await self._send(self.bot, chat_id, reply_to, cached, thread_id)
        except TelegramBadRequest as exc:
            if "file" not in str(exc).lower():
                raise
            log.info("%s: cached file_id rejected (%s), fetching again", link.key, exc)
            await self.cache.delete(link.key)
            return False
        log.info("%s: resent from cache", link.key)
        return True

    async def _run(self, link: Link, chat_id: int, reply_to: int, thread_id: int | None) -> None:
        async with self._slots:
            started = time.monotonic()
            workdir = Path(tempfile.mkdtemp(prefix="r2d2-"))
            try:
                # "typing…" while fetching the post and downloading/preparing its media
                async with self._status(chat_id, thread_id, "typing"):
                    post = await self._extract(link, self.ctx, workdir)
                    media = await self._download(self.ctx.client, post, workdir)
                    media = await self._prepare(media, workdir)
                if not media:
                    raise ExtractError("nothing left to send after preparation")
                ops = plan_sends(media, build_caption(post))
                fetched = time.monotonic()
                # then "sending video…" (or photo/file) while uploading to Telegram
                async with self._status(chat_id, thread_id, upload_action(media)):
                    sent: list[SendOp] = await self._send(self.bot, chat_id, reply_to, ops, thread_id)
                await self._remember(link, sent)
                log.info(
                    "%s: sent %d item(s) via %s, fetched in %.1fs, uploaded in %.1fs",
                    link.key, len(media), post.source, fetched - started, time.monotonic() - fetched,
                )
            finally:
                shutil.rmtree(workdir, ignore_errors=True)

    def _status(self, chat_id: int, thread_id: int | None, action: str) -> ChatActionSender:
        """Keep a chat status ("typing…", "sending video…") visible while the block runs."""
        return ChatActionSender(bot=self.bot, chat_id=chat_id, message_thread_id=thread_id, action=action)

    async def _remember(self, link: Link, sent: list[SendOp]) -> None:
        try:
            await self.cache.put(link.key, sent)
        except Exception:
            log.exception("%s: could not cache file_ids", link.key)

    async def _reply(self, chat_id: int, reply_to: int, thread_id: int | None, text: str) -> None:
        try:
            await self.bot.send_message(
                chat_id=chat_id,
                text=text,
                message_thread_id=thread_id,
                reply_parameters=ReplyParameters(message_id=reply_to, allow_sending_without_reply=True),
            )
        except Exception:
            log.exception("could not send error reply to %s", chat_id)
