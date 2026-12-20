"""Plain data types shared by every stage of a job."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class Site(StrEnum):
    X = "x"
    INSTAGRAM = "instagram"


@dataclass(frozen=True)
class Link:
    """A supported post link, in canonical form."""

    site: Site
    post_id: str
    url: str

    @property
    def key(self) -> str:
        return f"{self.site}:{self.post_id}"


class MediaKind(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"
    GIF = "gif"


@dataclass(frozen=True)
class Variant:
    """One encoding of a video (X offers several bitrates)."""

    url: str
    bitrate: int


@dataclass
class MediaItem:
    """One photo/video/GIF of a post, before download."""

    kind: MediaKind
    url: str | None
    local_path: Path | None = None
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    variants: list[Variant] = field(default_factory=list)


@dataclass
class Post:
    """What an extractor found behind a link."""

    link: Link
    url: str
    author_name: str | None
    author_handle: str | None
    text: str
    items: list[MediaItem]
    source: str


@dataclass
class LocalMedia:
    """A downloaded media file, ready to be prepared and sent."""

    kind: MediaKind
    path: Path
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    thumbnail: Path | None = None
    as_document: bool = False
    from_ytdlp: bool = False
