"""Data structures, source constants, and errors for local history import."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

SOURCE_IOS_BACKUP = "ios_backup"
SOURCE_IOS_FOLDER = "ios_folder"
SOURCE_ANDROID_BACKUP = "android_backup"
SOURCE_EXPORT_TXT = "export_txt"

ALL_SOURCES = (
    SOURCE_IOS_BACKUP,
    SOURCE_IOS_FOLDER,
    SOURCE_ANDROID_BACKUP,
    SOURCE_EXPORT_TXT,
)

MEDIA_KIND_IMAGE = "image"
MEDIA_KIND_VIDEO = "video"
MEDIA_KIND_AUDIO = "audio"
MEDIA_KIND_DOCUMENT = "document"
MEDIA_KIND_STICKER = "sticker"

ALL_MEDIA_KINDS = (
    MEDIA_KIND_IMAGE,
    MEDIA_KIND_VIDEO,
    MEDIA_KIND_AUDIO,
    MEDIA_KIND_DOCUMENT,
    MEDIA_KIND_STICKER,
)

MEDIA_DIRECTION_ALL = "all"
MEDIA_DIRECTION_RECEIVED = "received"
MEDIA_DIRECTION_SENT = "sent"

ALL_MEDIA_DIRECTIONS = (
    MEDIA_DIRECTION_ALL,
    MEDIA_DIRECTION_RECEIVED,
    MEDIA_DIRECTION_SENT,
)

PERIOD_ALL = "all"
PERIOD_LAST_MONTH = "last_month"
PERIOD_LAST_6_MONTHS = "last_6_months"
PERIOD_LAST_YEAR = "last_year"
PERIOD_CUSTOM = "custom"

ALL_PERIOD_PRESETS = (
    PERIOD_ALL,
    PERIOD_LAST_MONTH,
    PERIOD_LAST_6_MONTHS,
    PERIOD_LAST_YEAR,
    PERIOD_CUSTOM,
)

CHAT_SCOPE_ALL = "all"
CHAT_SCOPE_PRIVATE = "private"
CHAT_SCOPE_GROUPS = "groups"
CHAT_SCOPE_SELECTED = "selected"

ALL_CHAT_SCOPES = (
    CHAT_SCOPE_ALL,
    CHAT_SCOPE_PRIVATE,
    CHAT_SCOPE_GROUPS,
    CHAT_SCOPE_SELECTED,
)


class LocalImportError(Exception):
    """Expected, recoverable error during local conversation import."""

    def __init__(
        self,
        code: str,
        detail: str = "",
        earliest_ts: int = 0,
        latest_ts: int = 0,
    ):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail
        self.earliest_ts = int(earliest_ts or 0)
        self.latest_ts = int(latest_ts or 0)


@dataclass(frozen=True)
class DiscoveredIosBackup:
    """Metadata for a local iPhone/iPad backup found on Windows."""

    path: str
    device_name: str
    product_name: str
    last_backup_ts: int
    encrypted: bool


@dataclass
class ImportedMediaRef:
    """Reference and lazy byte loader for a media attachment in a backup."""

    kind: str  # "image" | "video" | "audio" | "document" | "sticker"
    mimetype: str = ""
    filename: str = ""
    file_size: int = 0
    duration: int = 0
    is_ptt: bool = False
    is_gif: bool = False
    source_path: str = ""
    loader: Callable[[], bytes | None] | None = None


@dataclass
class ImportedMessage:
    """Normalized intermediate message produced by any source reader."""

    chat_jid: str
    chat_name: str
    is_group: bool
    msg_id: str
    from_me: bool
    participant_jid: str
    participant_name: str
    timestamp: int
    message_type: str
    text: str = ""
    caption: str = ""
    starred: bool = False
    quoted_id: str = ""
    quoted_participant: str = ""
    quoted_text: str = ""
    latitude: float | None = None
    longitude: float | None = None
    location_name: str = ""
    vcard_name: str = ""
    vcard_text: str = ""
    media: ImportedMediaRef | None = None


@dataclass
class ImportedChat:
    """Normalized intermediate conversation metadata."""

    jid: str
    name: str = ""
    push_name: str = ""
    is_group: bool = False
    archived: bool = False


@dataclass
class ImportedContact:
    """Normalized intermediate contact metadata."""

    jid: str
    name: str = ""
    push_name: str = ""


@dataclass(frozen=True)
class SourceChatSummary:
    """Summary of one conversation found inside a local backup source."""

    jid: str
    display_name: str
    is_group: bool
    message_count: int = 0
    last_ts: int = 0
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportRequest:
    """Serializable parameters describing what the user asked to import."""

    source_kind: str
    source_path: str
    include_media: bool = True
    media_kinds: tuple[str, ...] = ALL_MEDIA_KINDS
    media_direction: str = MEDIA_DIRECTION_ALL
    secret: str = ""
    media_dir: str = ""
    target_chat_jid: str = ""
    target_chat_name: str = ""
    own_sender_name: str = ""
    date_from_ts: int = 0
    date_to_ts: int = 0
    chat_scope: str = CHAT_SCOPE_ALL
    selected_chat_jids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportPreview:
    """Summary returned before modifying the WinZapp database."""

    source_kind: str
    chat_count: int
    message_count: int
    media_count: int
    earliest_ts: int
    latest_ts: int
    warnings: tuple[str, ...] = ()
    estimated_bytes: int = 0
    available_bytes: int = -1
    source_earliest_ts: int = 0
    source_latest_ts: int = 0
    source_message_count: int = 0


@dataclass(frozen=True)
class ImportResult:
    """Counts and backup reference produced by a completed import."""

    added_messages: int
    skipped_messages: int
    added_chats: int
    added_contacts: int
    copied_media: int
    skipped_media: int
    backup_filename: str


@dataclass(frozen=True)
class SafetyBackupInfo:
    """A pre-import database backup stored inside the account folder."""

    path: str
    filename: str
    created_ts: int
    size_bytes: int


class CountedIterable:
    """Iterable carrying a known upfront count and idempotent close hook."""

    def __init__(
        self,
        iterable,
        total: int = 0,
        on_close: Callable[[], None] | None = None,
        *,
        source_message_count: int = 0,
        source_earliest_ts: int = 0,
        source_latest_ts: int = 0,
        period_has_matches: bool | None = None,
    ):
        self._iterable = iterable
        self._total = max(0, int(total))
        self._on_close = on_close
        self._closed = False
        self.source_message_count = max(0, int(source_message_count or 0))
        self.source_earliest_ts = max(0, int(source_earliest_ts or 0))
        self.source_latest_ts = max(0, int(source_latest_ts or 0))
        self.period_has_matches = period_has_matches

    def __len__(self) -> int:
        return self._total

    def __iter__(self):
        try:
            yield from self._iterable
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close_inner = getattr(self._iterable, "close", None)
        if callable(close_inner):
            close_inner()
        if self._on_close is not None:
            self._on_close()
