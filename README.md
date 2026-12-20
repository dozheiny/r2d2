# r2d2

A Telegram bot for your group chats. When someone posts an **Instagram** or **X/Twitter** link,
r2d2 replies to that message with the post's photos, videos and GIFs, plus the post's caption.

- Works only in the groups you list in `ALLOWED_CHAT_IDS`. Every other chat gets no reply at all.
- Albums for multi-photo/video posts (up to 10 per album, more are split).
- Videos play inline: size, duration and thumbnail are set, and their sound is kept.
- Caption = the post's text + `— Name (@handle) · Instagram/X` link. Text longer than Telegram's
  1024-character caption limit is shortened, and the full text follows as a reply.
- Fast: downloads run in parallel, and a link that was already posted is re-sent instantly from
  Telegram's own copy (file_id cache).
- Shows what it's doing: "typing…" while it fetches and downloads the post, then
  "sending video…" (or photo/file) while it uploads. The log line for each post says how long each
  part took (`fetched in 3.1s, uploaded in 9.4s`).

Sources: X posts come from the FxTwitter API (falls back to gallery-dl, then yt-dlp).
Instagram posts come from gallery-dl with your cookies file (falls back to yt-dlp, which handles
reels without a login).

## Setup

1. **Create the bot.** In Telegram, talk to [@BotFather](https://t.me/BotFather): `/newbot`, copy
   the token.
2. **Let it see group messages.** In BotFather: `/setprivacy` → pick your bot → **Disable**.
   Without this the bot only sees commands, not pasted links. If the bot is already in the group,
   remove it and add it back: the change only applies to groups it joins afterwards.
3. **Configure.** `cp .env.example .env`, then set `BOT_TOKEN`.
4. **Find your group's id.** Put any placeholder in `ALLOWED_CHAT_IDS` (e.g. `-1`), start the bot
   (see *Run*), add it to your group and post anything. The log prints:

   ```
   WARNING r2d2.bot: not in ALLOWED_CHAT_IDS: -1001234567890 'My group'
   ```

   Put that id in `ALLOWED_CHAT_IDS` (comma-separate several groups) and restart.
5. *(Optional)* Turn off **Allow Groups** in BotFather (`/mybots` → Bot Settings) after adding it
   to your groups, so nobody else can add it.

### Instagram cookies

Instagram blocks anonymous access to photo posts and carousels (reels still work without it).
Shared links (`instagram.com/share/...`) also need it, because only gallery-dl can resolve them.

1. Log in to Instagram in your browser with a **spare account** (automated use can get an account
   flagged).
2. Export its cookies in Netscape `cookies.txt` format with a browser extension
   (e.g. "Get cookies.txt LOCALLY").
3. Save it as `cookies/instagram.txt` and set `IG_COOKIES=cookies/instagram.txt` in `.env`.

When the bot starts answering photo posts with "Instagram wants a login…", the cookies have
expired: export them again.

## Run

Needs Python ≥ 3.12, [uv](https://docs.astral.sh/uv/) and `ffmpeg`.

```sh
make install   # uv sync
make run       # uv run --env-file .env python -m r2d2
```

`make` alone lists every target (tests, smoke check, Docker, updating extractors).

Or with Docker:

```sh
docker compose up -d --build
docker compose logs -f
```

`./data` keeps the file_id cache; `./cookies` is mounted read-only.

### Behind a proxy

Set `PROXY` and everything goes through it: Telegram, FxTwitter, gallery-dl, yt-dlp and the
media downloads.

```sh
PROXY=socks5h://127.0.0.1:1080          # SOCKS5, host names resolved by the proxy (recommended)
PROXY=socks5://user:password@host:1080  # SOCKS5 with a login
PROXY=http://127.0.0.1:8080             # HTTP proxy
```

`socks5h://` lets the proxy look up `instagram.com` and friends, so a censored local DNS doesn't
matter; `socks5://` resolves names on this machine first (Telegram always goes the `socks5h` way).
Without `PROXY`, the usual `HTTPS_PROXY` / `ALL_PROXY` variables are followed.
`TELEGRAM_PROXY` overrides the proxy for Telegram only, e.g. when just Telegram is blocked.

In Docker, `127.0.0.1` is the container itself: point it at the host instead (e.g.
`socks5h://host.docker.internal:1080` with `extra_hosts: ["host.docker.internal:host-gateway"]`),
or run with `network_mode: host`.

## Configuration (`.env`)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `BOT_TOKEN` | yes | — | Token from BotFather |
| `ALLOWED_CHAT_IDS` | yes | — | Comma-separated group ids the bot works in |
| `IG_COOKIES` | no | — | Instagram `cookies.txt` (needed for photo posts) |
| `X_COOKIES` | no | — | X `cookies.txt`, only used when FxTwitter is down |
| `MAX_CONCURRENT_JOBS` | no | 4 | Links processed at the same time |
| `DATA_DIR` | no | `data` | Where the cache database lives |
| `LOG_LEVEL` | no | INFO | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `PROXY` | no | — | Proxy for everything: `socks5h://host:port`, `socks5://user:pass@host:port` or `http://host:port` |
| `TELEGRAM_PROXY` | no | `PROXY`, else `HTTPS_PROXY`/`ALL_PROXY`/`HTTP_PROXY` | Proxy for api.telegram.org only |

## When a site changes

Instagram and X change often; the fix is usually a newer gallery-dl / yt-dlp:

```sh
make update-extractors   # upgrades gallery-dl + yt-dlp, then runs the tests
make docker-up           # if you run it in Docker
```

Check a link without Telegram (prints source, files, sizes and the send plan):

```sh
make smoke URL=https://x.com/...   # uses PROXY / IG_COOKIES / X_COOKIES from .env
uv run python scripts/smoke.py https://x.com/... [--ig-cookies cookies/instagram.txt] [--keep]
```

## Limits

- Telegram lets bots upload at most **50 MB** per file. The bot picks a video quality that fits;
  if none does, it re-encodes (up to 3 minutes) or replies that the video is too large.
- Photos over 10 MB, or with extreme dimensions, are sent as files.
- X captions depend on [FxTwitter](https://github.com/FxEmbed/FxEmbed). If it is down, media still
  arrives through the fallbacks but without the tweet text.
- Text-only tweets get no reply.

## Development

```sh
make test   # uv run pytest -q
```

Unit tests run offline against responses captured from the live services (`tests/fixtures/`);
media tests need `ffmpeg`.
