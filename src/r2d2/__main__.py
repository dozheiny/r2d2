import asyncio
import sys

from aiogram.exceptions import TelegramUnauthorizedError

from r2d2.bot import main
from r2d2.config import ConfigError


def run() -> None:
    try:
        asyncio.run(main())
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        sys.exit(2)
    except TelegramUnauthorizedError:
        print("config error: Telegram rejected BOT_TOKEN (check it with @BotFather)", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
