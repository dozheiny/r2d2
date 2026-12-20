# r2d2 — Instagram & X media bot for Telegram

Date: 2026-12-20 · Status: approved design, pending spec review

## 1. Goal

A Telegram bot that the owner adds to group chats. It works only in the
groups whose ids the owner configures. When anyone in one of those groups
posts an Instagram or X/Twitter link, the bot replies to that message with the
post's media — photos, videos and GIFs — and the post's caption. It does
nothing else: no commands, no private-chat use, no reaction to messages
without links. It must feel fast.

Out of scope: private chats, bot commands, TikTok, audio extraction / MP3
buttons, X Spaces, Instagram
profiles/highlights/saved collections, quote-tweet media, text-only tweets,
inline mode, a public multi-tenant deployment.

## 2. Decisions (agreed)

| Topic | Decision |
|---|---|
| Audience | Only the group ids the owner configures (`ALLOWED_CHAT_IDS`, required); everything else ignored |
| Upload path | Standard Telegram Bot API (50 MB per file) |
| Language | Python 3.14 (verified: aiogram 3.34, gallery-dl 1.32.22, yt-dlp 2026.12.12 import on 3.14.4) |
| Bot framework | aiogram 3 (async) |
| X source | FxTwitter API (`api.fxtwitter.com`), fallback gallery-dl → yt-dlp |
| Instagram source | gallery-dl with a cookies file, fallback yt-dlp (anonymous, videos only) |
| Audio | Videos keep their soundtrack; no separate audio feature |
| VCS | git, local only |

## 3. Evidence behind the source choice (probe, 2026-12-20, no login, this machine)

| Post | yt-dlp | gallery-dl | FxTwitter |
|---|---|---|---|
| IG reel / video carousel | works, caption in `description` | 401 | — |
| IG photo post | fails: "There is no video in this post" | 401 | — |
| X video tweet | works | works, but `content` empty | works: text, author, all variants |
| X photo tweet | fails: "No video could be found" | works, but `content` empty | works: text, `name=orig` photo |

`cdn.syndication.twimg.com/tweet-result` returned 403. The Instagram embed
page is client-rendered and exposes no media URLs.

Consequences: Instagram photos and carousels require a cookies file; X
captions come from FxTwitter and are lost only when FxTwitter is down.

## 4. Supported links

Matched anywhere in a message's text or caption (and in its URL entities):

- X: `x.com`, `twitter.com`, `mobile.twitter.com`, `fxtwitter.com`,
  `fixupx.com`, `vxtwitter.com`, `fixvx.com` — path `/<user>/status/<id>`
  (optionally followed by `/photo/N`, `/video/N`, query string). Also
  `/i/status/<id>` and `/i/web/status/<id>`.
- Instagram: `instagram.com` and `www.`/`m.`/`ddinstagram.com` hosts — paths
  `/p/<code>`, `/reel/<code>`, `/reels/<code>`, `/tv/<code>`,
  `/<user>/p/<code>`, `/<user>/reel/<code>`, and `/stories/<user>/<id>`
  (stories only work with cookies).

Each match becomes a `Link(site, post_id, url)` where `url` is the canonical
form (`https://x.com/i/status/<id>`, `https://www.instagram.com/p/<code>/`,
`https://www.instagram.com/stories/<user>/<id>/`). The cache key is
`f"{site}:{post_id}"`. Duplicate links within one message are processed once;
at most 5 links per message are processed.

## 5. Architecture

```
src/r2d2/
  __main__.py        entry point: python -m r2d2
  config.py          Settings loaded from environment / .env
  links.py           find_links(text) -> list[Link]          (pure)
  models.py          Link, MediaKind, MediaItem, Post, LocalMedia
  caption.py         build_caption(post) -> Caption           (pure)
  extractors/
    __init__.py      extract(link) -> Post   (per-site chain with fallback)
    twitter.py       FxTwitter client + parse_fxtwitter(json) -> Post
    gallerydl.py     gallery-dl DataJob wrapper + parse_gallerydl(messages) -> Post
                     (Instagram primary, X fallback)
    ytdlp.py         yt-dlp fallback: extract + download videos
  download.py        parallel async download of a Post's items -> list[LocalMedia]
  media.py           ffprobe, thumbnail, faststart remux, shrink-to-fit
  sender.py          plan_sends(media, caption) -> list[SendOp] (pure) + execute
  cache.py           SQLite file_id cache
  jobs.py            orchestrator: semaphore, in-flight dedupe, temp dirs
  bot.py             aiogram dispatcher, handlers, access control
tests/               pytest; fixtures/ holds real JSON captured from the probes
scripts/smoke.py     live check: extract + download a URL, print summary (no Telegram)
```

Each module depends only on modules above it in this list's data flow:
`bot → jobs → {cache, extractors, download, media, sender, caption}`;
`extractors/download/media/caption/sender` know nothing about aiogram except
`sender.execute`.

### 5.1 Data model

```python
class MediaKind(Enum): PHOTO, VIDEO, GIF

@dataclass
class MediaItem:
    kind: MediaKind
    url: str | None            # direct CDN URL; None when already local
    local_path: Path | None = None # set by the yt-dlp fallback (already downloaded)
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    variants: list[Variant] = []   # X videos: (url, bitrate, content_type)

@dataclass
class Post:
    link: Link                 # site, post_id, canonical url, cache key
    url: str                   # link shown in caption (source's own URL if known)
    author_name: str | None
    author_handle: str | None
    text: str                  # caption / tweet text, may be ""
    items: list[MediaItem]
    source: str                # "fxtwitter" | "gallery-dl" | "yt-dlp" (for logs)

@dataclass
class LocalMedia:
    kind: MediaKind
    path: Path
    width: int | None; height: int | None; duration: float | None
    thumbnail: Path | None
    as_document: bool = False  # oversized photo etc.
```

### 5.2 Extraction

**X (`twitter.py`)** — `GET https://api.fxtwitter.com/status/<id>` with a
generic User-Agent (`r2d2-telegram-bot`), 10 s timeout, shared
`httpx.AsyncClient`. Map `tweet.text`, `tweet.author.name`,
`tweet.author.screen_name`, and each entry of `tweet.media.all`:
`photo` → PHOTO with `url` (ensure `name=orig`); `video` → VIDEO;
`gif` → GIF; `width`, `height`, `duration`, `variants`.
HTTP 404 → `NotFound`; other failures → fall through to gallery-dl, then
yt-dlp. Fallback posts keep the author handle from gallery-dl's `author.name`
and have empty text.

Variant choice (`select_variant`): among mp4 variants, take the highest
bitrate whose estimated size `bitrate × duration / 8 × 1.1` is ≤ 48 MB; if
none fit, take the lowest-bitrate mp4. Unknown duration → highest bitrate.

**Instagram (`gallerydl.py`)** — run gallery-dl in-process
(`gallery_dl.job.DataJob(url, file=None)`, read `job.data` and
`job.exception`) in a worker thread, configured once at startup with
`extractor.instagram.cookies = IG_COOKIES` and `extractor.instagram.videos =
"merged"` (progressive mp4 with sound, no DASH); `audio` stays off. Map
gallery-dl messages of type 3 (`[3, url, metadata]`): `description` → text,
`username` → handle, `fullname` → name, `post_shortcode` → id, and per item
`extension`/`video_url` → kind, `width`, `height`.
Error messages of type -1: `401`/"login" → `LoginRequired`; "not found" /
"private" → `NotFound`. On `LoginRequired` or any other failure, fall back to
yt-dlp (works for reels and video-only carousels without cookies). If yt-dlp
also fails, raise the gallery-dl error (it is the more informative one).

**yt-dlp fallback (`ytdlp.py`)** — `YoutubeDL.extract_info(url,
download=True)` in a worker thread into the job's temp dir with format
`bv*[filesize<?48M]+ba/b[filesize<?48M]/bv*+ba/b`, `merge_output_format: mp4`,
cookies when configured, quiet, no playlist limit beyond 10. Returns a `Post`
whose items have `local_path` set (download step skips them). Caption from
`description`, handle from `channel`/`uploader_id`.

### 5.3 Download (`download.py`)

All items of a post download concurrently (`asyncio.gather`) with the shared
`httpx.AsyncClient` (connection pooling, redirects followed, 60 s read
timeout), streamed to `<tempdir>/<index>.<ext>`. A download over 50 MB is
still completed and handed to `media.shrink_to_fit`. Thumbnails are not
downloaded; they are generated locally (5.4).

### 5.4 Media preparation (`media.py`)

For each video/GIF: `ffprobe` → width, height, duration (overrides
metadata). Generate a thumbnail with ffmpeg (frame at min(1 s, duration/2),
scaled to fit 320×320, JPEG ≤ 200 KB). yt-dlp-merged files are remuxed with
`-c copy -movflags +faststart`; CDN files are used as-is.

Size rules:
- Video/GIF > 50 MB → `shrink_to_fit`: re-encode with libx264 `veryfast` +
  AAC 128k, video bitrate = `47 MB × 8 / duration − 128 kbps`; refuse if that
  is below 250 kbps or the encode takes over 180 s → `TooLarge`.
- Photo > 10 MB, or width + height > 10000, or aspect ratio > 20 → send as a
  document (`as_document=True`). Document > 50 MB → skipped and noted.

### 5.5 Captions (`caption.py`)

HTML parse mode, all user text escaped. Layout:

```
<post text>

— <b>Author Name</b> (@handle) · <a href="URL">Instagram|X</a>
```

The footer is always present. If the result exceeds 1024 characters
(visible text after HTML parsing, measured in
UTF-16 code units as Telegram does), the post text is cut at a word boundary with
`…` so the caption fits, and the full text is returned as `overflow` to be
sent as a separate reply message (split at 4096 characters). Empty text →
footer only.

### 5.6 Sending (`sender.py`)

`plan_sends(media, caption) -> list[SendOp]` is pure:
- 1 visual item → `send_photo` / `send_video` / `send_animation` (GIF).
- 2+ visual items → `send_media_group` chunks of ≤ 10; GIFs go as videos
  inside albums; a trailing chunk of 1 is sent as a single message.
- Caption goes on the first op only. Documents (oversized photos) go after
  the albums as one document group (or single document).
- Overflow text is a final `send_message`.
- Every op replies to the triggering message
  (`reply_parameters`, `allow_sending_without_reply=True`).
- Videos: `width`, `height`, `duration`, `thumbnail`,
  `supports_streaming=True`.

`execute(bot, chat_id, reply_to, ops)` performs the ops, shows a chat action
(`upload_video` if any video else `upload_photo`) while working, retries once
on `TelegramRetryAfter` after the given delay, and returns the resulting
`file_id`s in op order for the cache.

### 5.7 Cache (`cache.py`)

SQLite file (`DATA_DIR/cache.sqlite3`), table
`sent(key TEXT PRIMARY KEY, ops_json TEXT, created_at INTEGER)`. Stores the
planned ops with `file_id`s substituted for paths, plus caption/overflow.
Lookups/inserts via `asyncio.to_thread`. A cache hit re-sends the same ops by
`file_id` into the new chat — no extraction or download. If a cached send
fails with a Telegram "wrong file identifier" error, the entry is deleted and
the job runs fresh. Entries never expire (posts rarely change); a
`/forget <link>` command is out of scope.

### 5.8 Jobs (`jobs.py`)

`handle_link(link, chat_id, reply_to)`:
1. Cache hit → replay, done.
2. In-flight dedupe: if the same key is already running, await its result
   then replay from cache.
3. Acquire global semaphore (`MAX_CONCURRENT_JOBS`, default 4).
4. Temp dir → extract → download → prepare → plan → execute → cache →
   remove temp dir (always, in `finally`).

### 5.9 Bot (`bot.py`)

- One handler: messages in groups/supergroups whose text or caption contains
  supported links. No commands. Private chats, channels and messages without
  links are ignored silently.
- Access: the bot serves only chats whose id is in `ALLOWED_CHAT_IDS`.
  Messages from any other chat (other groups, private chats, channels) are
  ignored without a reply. The first time the bot sees a message from a
  group that is not allowed, it logs that group's id and title once at
  WARNING ("not in ALLOWED_CHAT_IDS: -100123… 'Group title'"), so the owner
  can add the bot to a group, post anything, and copy the id from the log.
- Startup: `ALLOWED_CHAT_IDS` empty or unparsable → the bot exits with a clear
  error instead of starting.
- Groups require BotFather `/setprivacy` → Disable (documented in README),
  otherwise the bot only sees commands.
- Each link is handled in its own task so a slow video does not block other
  messages.

### 5.10 Errors (user-facing replies)

| Condition | Reply |
|---|---|
| `NotFound` / private | "Couldn't open that post — it may be private or deleted." |
| `LoginRequired` (IG, all fallbacks failed) | "Instagram wants a login for this one. The bot owner needs to refresh the cookies file." |
| `TooLarge` | "That video is over Telegram's 50 MB limit for bots and couldn't be shrunk enough." |
| Post has no media (e.g. text-only tweet) | no reply |
| Anything else | "Couldn't download that one, sorry." (full traceback logged) |

## 6. Configuration (`.env`)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `BOT_TOKEN` | yes | — | From BotFather |
| `ALLOWED_CHAT_IDS` | yes | — | Comma-separated group ids the bot works in (e.g. `-1001234567890`); nothing else is served |
| `IG_COOKIES` | no | empty | Path to Netscape cookies.txt for Instagram |
| `X_COOKIES` | no | empty | Optional cookies.txt for gallery-dl/yt-dlp X fallback |
| `MAX_CONCURRENT_JOBS` | no | 4 | Parallel link jobs |
| `DATA_DIR` | no | `./data` | Cache database location |
| `LOG_LEVEL` | no | INFO | Logging level |

## 7. Packaging & running

- `pyproject.toml` (uv, `requires-python >= 3.12`), deps: aiogram, httpx,
  gallery-dl, yt-dlp; dev: pytest, pytest-asyncio. System: ffmpeg/ffprobe.
- `uv run python -m r2d2` locally.
- `Dockerfile` (`python:3.14-slim` + ffmpeg) and `docker-compose.yml`
  mounting `./data` and `./cookies`, `restart: unless-stopped`.
- `README.md`: BotFather setup (token, `/setprivacy` → Disable, adding the
  bot to a group), finding the group id in the log and putting it in
  `ALLOWED_CHAT_IDS`,
  exporting Instagram cookies from a spare account, running, updating
  gallery-dl/yt-dlp when sites change.

## 8. Testing

- Unit (pytest, no network): `links` (all URL shapes above, junk, multiple
  links, dedupe), `caption` (escaping, footer, truncation at 1024, overflow
  split), `twitter.parse_fxtwitter` + `select_variant` (fixtures captured from
  the live API), `instagram.parse_gallerydl` (fixture of gallery-dl output;
  error-message mapping), `sender.plan_sends` (1 item, 2–10, 11+, GIF in
  album, trailing single, documents, overflow), `cache` (round-trip, delete).
- Media (needs ffmpeg, no network): generate a 2 s test video with ffmpeg,
  check probe values, thumbnail size limits, faststart remux, and
  `shrink_to_fit` bitrate math.
- Live smoke (`scripts/smoke.py <url>`, manual): extract + download + prepare
  and print the plan, without Telegram. Run against public X photo, multi-video
  and Instagram reel posts during implementation.

**Known verification gap:** gallery-dl's Instagram output could not be captured
without cookies (all requests returned 401). The Instagram photo/carousel
fixture is built from gallery-dl's documented metadata keys; the owner must
run `scripts/smoke.py` with a real `IG_COOKIES` file to confirm before relying
on it.

## 9. Risks

- Instagram and X change frequently; the fix is usually upgrading gallery-dl /
  yt-dlp (README explains). FxTwitter is a third-party service; if it is down,
  X media still arrives via fallback but without text.
- Instagram may flag the cookie account for automated use: use a spare
  account, keep `MAX_CONCURRENT_JOBS` modest.
- 50 MB cap: long high-bitrate videos are re-encoded (slower) or refused.
- Strangers can still add the bot to their groups, but it stays silent there
  (allowlist). Optionally turn off BotFather's "Allow Groups" after adding it
  to your own groups.
