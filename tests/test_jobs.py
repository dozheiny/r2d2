import asyncio
import logging
import re
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendPhoto

from r2d2.cache import FileCache
from r2d2.errors import NoMedia, NotFound
from r2d2.jobs import JobRunner, upload_action
from r2d2.models import Link, LocalMedia, MediaItem, MediaKind, Post, Site
from r2d2.sender import OutMedia, SendOp

LINK = Link(Site.X, "1", "https://x.com/i/status/1")
CACHED = [SendOp("photo", [OutMedia("photo", "fid-cached")], caption="cap")]


class FakeBot:
    id = 42

    def __init__(self, events=None):
        self.messages, self.actions = [], []
        self.events = events if events is not None else []

    async def send_message(self, **kw):
        self.messages.append(kw)

    async def send_chat_action(self, **kw):
        self.actions.append(kw)
        self.events.append(kw["action"])


class Pipeline:
    """Fake extract/download/prepare/send that record what happened."""

    def __init__(self, error=None, delay=0.0, stale_first_send=False):
        self.error, self.delay, self.stale_first_send = error, delay, stale_first_send
        self.extract_calls, self.sends, self.workdirs = 0, [], []

    async def extract(self, link, ctx, workdir):
        self.extract_calls += 1
        self.workdirs.append(workdir)
        assert workdir.is_dir()
        await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return Post(link, link.url, "Name", "handle", "text", [MediaItem(MediaKind.PHOTO, "u")], "fake")

    async def download(self, client, post, workdir):
        path = workdir / "01.jpg"
        path.write_bytes(b"x")
        return [LocalMedia(MediaKind.PHOTO, path, 10, 10)]

    async def prepare(self, media, workdir):
        return media

    async def send(self, bot, chat_id, reply_to, ops, thread_id=None):
        self.sends.append((chat_id, reply_to, ops, thread_id))
        if self.stale_first_send:
            self.stale_first_send = False
            raise TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="Bad Request: wrong file identifier")
        return [SendOp(op.method, [OutMedia(m.type, f"fid-{chat_id}") for m in op.media], op.caption, op.text) for op in ops]


def runner(tmp_path, pipe, bot=None):
    bot = bot or FakeBot()
    cache = FileCache(tmp_path / "cache.sqlite3")
    r = JobRunner(
        bot=bot, cache=cache, ctx=SimpleNamespace(client=None), max_jobs=2,
        extract=pipe.extract, download=pipe.download, prepare=pipe.prepare, send=pipe.send,
    )
    return r, bot, cache


async def test_fresh_job_sends_and_caches(tmp_path):
    pipe = Pipeline()
    r, bot, cache = runner(tmp_path, pipe)
    await r.handle(LINK, -100, 7, thread_id=3)
    [(chat_id, reply_to, ops, thread_id)] = pipe.sends
    assert (chat_id, reply_to, thread_id) == (-100, 7, 3)
    assert ops[0].method == "photo" and "— <b>Name</b> (@handle)" in ops[0].caption
    assert await cache.get(LINK.key) == [SendOp("photo", [OutMedia("photo", "fid--100")], ops[0].caption)]
    assert bot.messages == []


async def test_cache_hit_skips_extract(tmp_path):
    pipe = Pipeline()
    r, _, cache = runner(tmp_path, pipe)
    await cache.put(LINK.key, CACHED)
    await r.handle(LINK, -100, 7)
    assert pipe.extract_calls == 0 and pipe.sends[0][2] == CACHED


async def test_concurrent_same_link_downloads_once(tmp_path):
    pipe = Pipeline(delay=0.05)
    r, _, _ = runner(tmp_path, pipe)
    await asyncio.gather(r.handle(LINK, -100, 7), r.handle(LINK, -200, 8))
    assert pipe.extract_calls == 1 and len(pipe.sends) == 2
    # Either chat may win the race; the other reply must reuse the winner's file_ids.
    (first_chat, _, first_ops, _), (second_chat, _, second_ops, _) = pipe.sends
    assert {first_chat, second_chat} == {-100, -200}
    assert not isinstance(first_ops[0].media[0].file, str)  # fresh upload from a local file
    assert second_ops[0].media[0].file == f"fid-{first_chat}"


async def test_concurrent_failure_is_shared(tmp_path):
    pipe = Pipeline(error=NotFound("gone"), delay=0.05)
    r, bot, _ = runner(tmp_path, pipe)
    await asyncio.gather(r.handle(LINK, -100, 7), r.handle(LINK, -200, 8))
    assert pipe.extract_calls == 1
    assert sorted(m["chat_id"] for m in bot.messages) == [-200, -100]
    assert all(m["text"] == NotFound.user_message for m in bot.messages)


async def test_not_found_replies_with_copy(tmp_path):
    r, bot, _ = runner(tmp_path, Pipeline(error=NotFound("gone")))
    await r.handle(LINK, -100, 7, thread_id=3)
    [msg] = bot.messages
    assert msg["text"] == "Couldn't open that post — it may be private or deleted."
    assert msg["reply_parameters"].message_id == 7 and msg["message_thread_id"] == 3


async def test_no_media_is_silent(tmp_path):
    r, bot, _ = runner(tmp_path, Pipeline(error=NoMedia("text only")))
    await r.handle(LINK, -100, 7)
    assert bot.messages == []


async def test_unexpected_error_generic_reply(tmp_path):
    r, bot, _ = runner(tmp_path, Pipeline(error=RuntimeError("boom")))
    await r.handle(LINK, -100, 7)
    assert [m["text"] for m in bot.messages] == ["Couldn't download that one, sorry."]


async def test_tempdir_removed_on_success_and_failure(tmp_path):
    ok = Pipeline()
    r, _, _ = runner(tmp_path, ok)
    await r.handle(LINK, -100, 7)
    bad = Pipeline(error=RuntimeError("boom"))
    r2, _, _ = runner(tmp_path / "other", bad)
    await r2.handle(LINK, -100, 7)
    assert not ok.workdirs[0].exists() and not bad.workdirs[0].exists()


async def test_stale_file_id_refetches(tmp_path):
    pipe = Pipeline(stale_first_send=True)
    r, bot, cache = runner(tmp_path, pipe)
    await cache.put(LINK.key, CACHED)
    await r.handle(LINK, -100, 7)
    assert pipe.extract_calls == 1 and len(pipe.sends) == 2 and bot.messages == []
    assert (await cache.get(LINK.key))[0].media[0].file == "fid--100"


def media(kind, as_document=False):
    return LocalMedia(kind, None, 10, 10, as_document=as_document)


@pytest.mark.parametrize(
    "items,action",
    [
        ([media(MediaKind.PHOTO)], "upload_photo"),
        ([media(MediaKind.PHOTO), media(MediaKind.VIDEO)], "upload_video"),
        ([media(MediaKind.GIF)], "upload_video"),
        ([media(MediaKind.PHOTO, as_document=True)], "upload_document"),
        ([media(MediaKind.PHOTO), media(MediaKind.PHOTO, as_document=True)], "upload_photo"),
    ],
)
def test_upload_action_follows_media(items, action):
    assert upload_action(items) == action


class VideoPipeline(Pipeline):
    """A video post whose fetch and send take a moment, logging each phase into ``events``."""

    def __init__(self, events):
        super().__init__()
        self.events = events

    async def extract(self, link, ctx, workdir):
        await asyncio.sleep(0.02)
        self.events.append("extract")
        return Post(link, link.url, None, None, "", [MediaItem(MediaKind.VIDEO, "u")], "fake")

    async def download(self, client, post, workdir):
        path = workdir / "01.mp4"
        path.write_bytes(b"x")
        self.events.append("download")
        return [LocalMedia(MediaKind.VIDEO, path, 10, 10, 1.0)]

    async def send(self, bot, chat_id, reply_to, ops, thread_id=None):
        await asyncio.sleep(0.02)
        self.events.append("send")
        return await super().send(bot, chat_id, reply_to, ops, thread_id)


async def test_shows_typing_while_fetching_then_uploading_video(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="r2d2.jobs")
    events = []
    bot = FakeBot(events)
    r, _, _ = runner(tmp_path, VideoPipeline(events), bot)
    await r.handle(LINK, -100, 7, thread_id=3)
    assert events == ["typing", "extract", "download", "upload_video", "send"]
    assert {(a["chat_id"], a["message_thread_id"]) for a in bot.actions} == {(-100, 3)}
    assert re.search(r"fetched in \d+\.\ds, uploaded in \d+\.\ds", caplog.text)


async def test_cached_resend_shows_no_status(tmp_path):
    pipe = Pipeline()
    r, bot, cache = runner(tmp_path, pipe)
    await cache.put(LINK.key, CACHED)
    await r.handle(LINK, -100, 7)
    assert bot.actions == []
