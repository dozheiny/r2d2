"""Failures a job can end with, and the reply each one gets in the group."""

from __future__ import annotations

from typing import ClassVar

GENERIC_FAILURE = "Couldn't download that one, sorry."


class BotError(Exception):
    """Base class. ``user_message`` is the reply text; None means stay silent."""

    user_message: ClassVar[str | None] = GENERIC_FAILURE


class NotFound(BotError):
    user_message = "Couldn't open that post — it may be private or deleted."


class LoginRequired(BotError):
    user_message = "Instagram wants a login for this one. The bot owner needs to refresh the cookies file."


class TooLarge(BotError):
    user_message = "That video is over Telegram's 50 MB limit for bots and couldn't be shrunk enough."


class NoMedia(BotError):
    user_message = None


class ExtractError(BotError):
    user_message = GENERIC_FAILURE
