from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendPhoto
from aiogram.types import FSInputFile, InputMediaPhoto, InputMediaVideo

from r2d2.caption import Caption
from r2d2.models import LocalMedia, MediaKind
from r2d2.sender import OutMedia, SendOp, execute, plan_sends

PHOTO, VIDEO, GIF = MediaKind.PHOTO, MediaKind.VIDEO, MediaKind.GIF
CAP = Caption("cap", [])


def lm(kind, name, doc=False):
    thumb = Path(f"{name}.thumb.jpg") if kind is not PHOTO else None
    return LocalMedia(kind, Path(name), width=100, height=100, duration=2.4, thumbnail=thumb, as_document=doc)


def test_single_photo():
    [op] = plan_sends([lm(PHOTO, "a.jpg")], CAP)
    assert op.method == "photo" and op.caption == "cap" and op.media[0].file == Path("a.jpg")
    assert op.media[0].type == "photo"


def test_single_video_carries_playback_fields():
    [op] = plan_sends([lm(VIDEO, "v.mp4")], CAP)
    assert op.method == "video"
    assert op.media[0] == OutMedia("video", Path("v.mp4"), 100, 100, 2, Path("v.mp4.thumb.jpg"))


def test_single_gif_is_animation_but_video_in_album():
    assert plan_sends([lm(GIF, "g.mp4")], CAP)[0].method == "animation"
    assert plan_sends([lm(GIF, "g.mp4")], CAP)[0].media[0].type == "animation"
    [op] = plan_sends([lm(PHOTO, "a.jpg"), lm(GIF, "g.mp4")], CAP)
    assert op.method == "media_group" and [m.type for m in op.media] == ["photo", "video"]


def test_eleven_items_split_10_plus_single():
    ops = plan_sends([lm(PHOTO, f"{i}.jpg") for i in range(10)] + [lm(GIF, "g.mp4")], CAP)
    assert [o.method for o in ops] == ["media_group", "animation"]
    assert [o.caption for o in ops] == ["cap", None] and len(ops[0].media) == 10


def test_twenty_items_two_albums():
    ops = plan_sends([lm(PHOTO, f"{i}.jpg") for i in range(20)], CAP)
    assert [(o.method, len(o.media)) for o in ops] == [("media_group", 10), ("media_group", 10)]


def test_documents_after_visuals_and_overflow_last():
    ops = plan_sends([lm(PHOTO, "big.jpg", doc=True), lm(VIDEO, "v.mp4")], Caption("cap", ["full text"]))
    assert [(o.method, o.caption, o.text) for o in ops] == [
        ("video", "cap", None),
        ("document", None, None),
        ("message", None, "full text"),
    ]
    assert ops[0].media[0].duration == 2


def test_only_documents_get_caption():
    assert plan_sends([lm(PHOTO, "a.jpg", doc=True)], CAP)[0].caption == "cap"
    ops = plan_sends([lm(PHOTO, "a.jpg", doc=True), lm(PHOTO, "b.jpg", doc=True)], CAP)
    assert [(o.method, [m.type for m in o.media]) for o in ops] == [("media_group", ["document", "document"])]


def test_nothing_to_send_but_text():
    assert plan_sends([], Caption("cap", ["more"])) == [SendOp("message", text="more")]


class FakeBot:
    def __init__(self, fail_first=None):
        self.calls = []
        self.fail_first = fail_first
        self.counter = 0

    def _fid(self, prefix):
        self.counter += 1
        return f"fid-{prefix}-{self.counter}"

    def _record(self, name, kwargs):
        self.calls.append((name, kwargs))
        if self.fail_first == name:
            self.fail_first = None
            raise TelegramRetryAfter(method=SendPhoto(chat_id=1, photo="x"), message="flood", retry_after=0)

    async def send_photo(self, **kw):
        self._record("send_photo", kw)
        return SimpleNamespace(photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id=self._fid("photo"))])

    async def send_video(self, **kw):
        self._record("send_video", kw)
        return SimpleNamespace(video=SimpleNamespace(file_id=self._fid("video")))

    async def send_animation(self, **kw):
        self._record("send_animation", kw)
        return SimpleNamespace(animation=SimpleNamespace(file_id=self._fid("anim")))

    async def send_document(self, **kw):
        self._record("send_document", kw)
        return SimpleNamespace(document=SimpleNamespace(file_id=self._fid("doc")))

    async def send_media_group(self, **kw):
        self._record("send_media_group", kw)
        out = []
        for m in kw["media"]:
            if isinstance(m, InputMediaPhoto):
                out.append(SimpleNamespace(photo=[SimpleNamespace(file_id=self._fid("photo"))]))
            elif isinstance(m, InputMediaVideo):
                out.append(SimpleNamespace(video=SimpleNamespace(file_id=self._fid("video"))))
            else:
                out.append(SimpleNamespace(document=SimpleNamespace(file_id=self._fid("doc"))))
        return out

    async def send_message(self, **kw):
        self._record("send_message", kw)
        return SimpleNamespace()


async def test_execute_replies_and_collects_file_ids(tmp_path):
    files = {}
    for name in ("a.jpg", "b.jpg", "v.mp4", "v.thumb.jpg", "solo.mp4"):
        files[name] = tmp_path / name
        files[name].write_bytes(b"x")
    ops = [
        SendOp("media_group", [OutMedia("photo", files["a.jpg"]), OutMedia("video", files["v.mp4"], 640, 360, 2, files["v.thumb.jpg"])], caption="cap"),
        SendOp("video", [OutMedia("video", files["solo.mp4"], 10, 10, 1)]),
        SendOp("message", text="overflow"),
    ]
    bot = FakeBot()
    sent = await execute(bot, chat_id=-100, reply_to=77, ops=ops, thread_id=5)

    for name, kw in bot.calls:
        assert kw["chat_id"] == -100 and kw["message_thread_id"] == 5
        assert kw["reply_parameters"].message_id == 77
        assert kw["reply_parameters"].allow_sending_without_reply is True
    group_kw = bot.calls[0][1]
    assert group_kw["media"][0].caption == "cap" and group_kw["media"][0].parse_mode == "HTML"
    assert group_kw["media"][1].supports_streaming is True and isinstance(group_kw["media"][1].thumbnail, FSInputFile)
    assert isinstance(group_kw["media"][0].media, FSInputFile)
    video_kw = bot.calls[1][1]
    assert video_kw["supports_streaming"] is True and video_kw["width"] == 10 and video_kw.get("caption") is None
    msg_kw = bot.calls[2][1]
    assert msg_kw["text"] == "overflow" and msg_kw.get("parse_mode") is None

    assert [m.file for m in sent[0].media] == ["fid-photo-1", "fid-video-2"]
    assert all(m.thumbnail is None for op in sent for m in op.media)
    assert sent[1].media[0].file == "fid-video-3" and sent[2] == ops[2]


async def test_execute_with_file_ids_passes_strings():
    bot = FakeBot()
    await execute(bot, chat_id=1, reply_to=2, ops=[SendOp("photo", [OutMedia("photo", "fid-cached")], caption="c")])
    name, kw = bot.calls[0]
    assert name == "send_photo" and kw["photo"] == "fid-cached" and kw["parse_mode"] == "HTML"


async def test_execute_retries_once_on_retry_after():
    bot = FakeBot(fail_first="send_photo")
    sent = await execute(bot, chat_id=1, reply_to=2, ops=[SendOp("photo", [OutMedia("photo", "fid-x")])])
    assert [c[0] for c in bot.calls] == ["send_photo", "send_photo"]
    assert sent[0].media[0].file.startswith("fid-photo")
