"""Turn prepared media into Telegram sends (pure plan), then perform them."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import FSInputFile, InputMediaDocument, InputMediaPhoto, InputMediaVideo, ReplyParameters

from r2d2.caption import Caption
from r2d2.models import LocalMedia, MediaKind

ALBUM_MAX = 10
HTML = "HTML"


@dataclass
class OutMedia:
    type: str  # "photo" | "video" | "animation" | "document"
    file: Path | str  # Path = upload, str = Telegram file_id
    width: int | None = None
    height: int | None = None
    duration: int | None = None
    thumbnail: Path | None = None


@dataclass
class SendOp:
    method: str  # "photo" | "video" | "animation" | "document" | "media_group" | "message"
    media: list[OutMedia] = field(default_factory=list)
    caption: str | None = None
    text: str | None = None


def _duration(seconds: float | None) -> int | None:
    return None if seconds is None else max(1, round(seconds))


def _out(m: LocalMedia, in_album: bool) -> OutMedia:
    if m.as_document:
        return OutMedia("document", m.path)
    if m.kind is MediaKind.PHOTO:
        return OutMedia("photo", m.path)
    kind = "animation" if m.kind is MediaKind.GIF and not in_album else "video"
    return OutMedia(kind, m.path, m.width, m.height, _duration(m.duration), m.thumbnail)


def _ops_for(items: list[LocalMedia]) -> list[SendOp]:
    ops = []
    for start in range(0, len(items), ALBUM_MAX):
        chunk = items[start : start + ALBUM_MAX]
        if len(chunk) == 1:
            out = _out(chunk[0], in_album=False)
            ops.append(SendOp(out.type, [out]))
        else:
            ops.append(SendOp("media_group", [_out(m, in_album=True) for m in chunk]))
    return ops


def plan_sends(media: list[LocalMedia], caption: Caption) -> list[SendOp]:
    visual = [m for m in media if not m.as_document]
    documents = [m for m in media if m.as_document]
    ops = _ops_for(visual) + _ops_for(documents)
    if ops:
        ops[0].caption = caption.html
    ops.extend(SendOp("message", text=chunk) for chunk in caption.overflow)
    return ops


# --- execution ---------------------------------------------------------------------------


def _input_file(file: Path | str) -> Any:
    return FSInputFile(file) if isinstance(file, Path) else file


def _thumb(m: OutMedia) -> FSInputFile | None:
    return FSInputFile(m.thumbnail) if m.thumbnail is not None else None


def _caption_kwargs(caption: str | None) -> dict:
    return {"caption": caption, "parse_mode": HTML} if caption else {}


def _input_media(m: OutMedia, caption: str | None) -> Any:
    extra = _caption_kwargs(caption)
    if m.type == "photo":
        return InputMediaPhoto(media=_input_file(m.file), **extra)
    if m.type == "document":
        return InputMediaDocument(media=_input_file(m.file), **extra)
    return InputMediaVideo(
        media=_input_file(m.file),
        thumbnail=_thumb(m),
        width=m.width,
        height=m.height,
        duration=m.duration,
        supports_streaming=True,
        **extra,
    )


def _file_id(message: Any) -> str:
    photos = getattr(message, "photo", None)
    if photos:
        return photos[-1].file_id
    for attr in ("video", "animation", "document"):
        obj = getattr(message, attr, None)
        if obj is not None:
            return obj.file_id
    raise RuntimeError("Telegram response carried no file")


def _sent(m: OutMedia, file_id: str) -> OutMedia:
    return replace(m, file=file_id, thumbnail=None)


async def _send_op(bot: Bot, op: SendOp, common: dict) -> SendOp:
    if op.method == "message":
        await bot.send_message(text=op.text, **common)
        return op

    if op.method == "media_group":
        media = [_input_media(m, op.caption if i == 0 else None) for i, m in enumerate(op.media)]
        messages = await bot.send_media_group(media=media, **common)
        return replace(op, media=[_sent(m, _file_id(msg)) for m, msg in zip(op.media, messages, strict=True)])

    m = op.media[0]
    kwargs: dict[str, Any] = {op.method: _input_file(m.file), **_caption_kwargs(op.caption), **common}
    if op.method in ("video", "animation"):
        kwargs.update(width=m.width, height=m.height, duration=m.duration, thumbnail=_thumb(m))
    if op.method == "video":
        kwargs["supports_streaming"] = True
    message = await getattr(bot, f"send_{op.method}")(**kwargs)
    return replace(op, media=[_sent(m, _file_id(message))])


async def _retry_once(call: Callable[[], Awaitable[SendOp]]) -> SendOp:
    try:
        return await call()
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        return await call()


async def execute(
    bot: Bot, chat_id: int, reply_to: int, ops: list[SendOp], thread_id: int | None = None
) -> list[SendOp]:
    """Send ``ops`` as replies to ``reply_to``; return them with Telegram file_ids in place of paths."""
    common = {
        "chat_id": chat_id,
        "message_thread_id": thread_id,
        "reply_parameters": ReplyParameters(message_id=reply_to, allow_sending_without_reply=True),
    }
    sent = []
    for op in ops:
        sent.append(await _retry_once(lambda op=op: _send_op(bot, op, common)))
    return sent
