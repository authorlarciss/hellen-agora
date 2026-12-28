"""Canonical archive/object identity and archive catalog card DTOs.

ADR-0013 fixes object identity as the immutable triple
`(archive_id, kind, object_id)`. Legacy ``EntityId`` values are represented as
same-archive shorthand and can be converted with explicit archive/kind context
via :meth:`ObjectRef.from_legacy`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast
from urllib.parse import quote, unquote

from hellen_alphabet.psi.contracts.alpha import Kind
from hellen_axis.psi.contracts.alpha import EntityId

ARCHIVE_ID_MAX_LENGTH = 128
ARCHIVE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
OBJECT_ID_MAX_LENGTH = 512
TYPE_ID_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
ARCHIVE_URI_PREFIX = "hellen://archive/"
LEGACY_ENTITY_URI_PREFIX = "hellen://axis/entity/"
_URI_SAFE = "._-:"


def _require_no_controls(value: str, *, what: str) -> None:
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError(f"{what} contains control characters")


def _validate_archive_id(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("archive_id must be a string")
    if value != value.strip():
        raise ValueError("archive_id must not contain leading/trailing whitespace")
    if ARCHIVE_ID_RE.fullmatch(value) is None:
        raise ValueError(
            "archive_id must start with alphanumeric and contain only "
            "letters, digits, '.', '_', ':' or '-'"
        )
    if len(value) > ARCHIVE_ID_MAX_LENGTH:
        raise ValueError(f"archive_id is too long (max {ARCHIVE_ID_MAX_LENGTH})")
    return value


@dataclass(frozen=True, slots=True, eq=False)
class ArchiveId:
    """Stable opaque archive id (never reused after purge)."""

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _validate_archive_id(self.value))

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"ArchiveId({self.value!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ArchiveId):
            return self.value == other.value
        if isinstance(other, str):
            return self.value == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.value)

    def __lt__(self, other: object) -> bool:
        if isinstance(other, ArchiveId):
            return self.value < other.value
        if isinstance(other, str):
            return self.value < other
        return NotImplemented

    @classmethod
    def parse(cls, value: ArchiveId | str | Mapping[str, Any] | Any) -> ArchiveId:
        if isinstance(value, cls):
            return value
        if not isinstance(value, (str, Mapping)):
            archive_id = getattr(value, "archive_id", None)
            if archive_id is not None:
                return cls.parse(archive_id)
            raise ValueError("archive_id must be a string, mapping or entity")
        if isinstance(value, Mapping):
            raw: Any = value.get("value", value.get("archive_id", value.get("id")))
            if raw is None:
                raise ValueError("archive_id mapping requires one of value/archive_id/id")
            if isinstance(raw, cls):
                return raw
            if not isinstance(raw, str):
                raise ValueError("archive_id value must be a string")
            return cls(raw)
        if not isinstance(value, str):
            raise ValueError("archive_id must be a string")
        return cls(value)

    @classmethod
    def from_str(cls, value: str) -> ArchiveId:
        return cls.parse(value)

    coerce = parse
    validate = parse
    from_dict = parse

    def serialize(self) -> str:
        return self.value

    def to_dict(self) -> dict[str, str]:
        return {"value": self.value}

    @classmethod
    def from_legacy(
        cls,
        entity_id: EntityId | str | None = None,
        *,
        default: ArchiveId | str | None = None,
    ) -> ArchiveId:
        """Return the default legacy archive id for old single-storage data."""
        del entity_id
        if default is not None:
            return cls.parse(default)
        return DEFAULT_LEGACY_ARCHIVE_ID

    @classmethod
    def legacy(cls) -> ArchiveId:
        return DEFAULT_LEGACY_ARCHIVE_ID

    @classmethod
    def from_entity(cls, entity: Any) -> ArchiveId:
        """Extract and validate the archive scope of an axis Entity."""
        archive_id = getattr(entity, "archive_id", None)
        if archive_id is None:
            raise ValueError("entity has no archive_id")
        return cls.parse(archive_id)


DEFAULT_LEGACY_ARCHIVE_ID = ArchiveId("legacy")
LEGACY_ARCHIVE_ID = DEFAULT_LEGACY_ARCHIVE_ID
DEFAULT_ARCHIVE_ID = DEFAULT_LEGACY_ARCHIVE_ID.value
DEFAULT_LEGACY_OBJECT_KIND = Kind("legacy.object")
LEGACY_OBJECT_KIND = DEFAULT_LEGACY_OBJECT_KIND


def _validate_kind(value: Kind | str) -> Kind:
    if isinstance(value, Kind):
        return value
    return Kind(value)


def _validate_object_id(value: EntityId | str) -> str:
    if not isinstance(value, str):
        raise ValueError("object_id must be a string")
    if not value or value != value.strip():
        raise ValueError("object_id must be non-empty without surrounding whitespace")
    _require_no_controls(value, what="object_id")
    if len(value) > OBJECT_ID_MAX_LENGTH:
        raise ValueError(f"object_id is too long (max {OBJECT_ID_MAX_LENGTH})")
    return value


@dataclass(frozen=True, slots=True)
class ObjectRef:
    """Canonical object identity: ``(archive_id, kind, object_id)``."""

    archive_id: ArchiveId | str
    kind: Kind | str
    object_id: EntityId | str

    def __post_init__(self) -> None:
        object.__setattr__(self, "archive_id", ArchiveId.parse(self.archive_id))
        object.__setattr__(self, "kind", _validate_kind(self.kind))
        object.__setattr__(self, "object_id", _validate_object_id(self.object_id))

    @property
    def id(self) -> str:
        return self.object_id

    @property
    def identity(self) -> tuple[str, str, str]:
        return (str(self.archive_id), str(self.kind), self.object_id)

    @property
    def local_key(self) -> tuple[str, str]:
        """Archive-local uniqueness key ``(archive_id, object_id)``."""
        return (str(self.archive_id), self.object_id)

    archive_object_key = local_key
    collision_key = local_key
    key = identity

    def __str__(self) -> str:
        return self.to_uri()

    def to_uri(self) -> str:
        return (
            f"{ARCHIVE_URI_PREFIX}"
            f"{quote(str(self.archive_id), safe=_URI_SAFE)}/"
            f"{quote(str(self.kind), safe=_URI_SAFE)}/"
            f"{quote(self.object_id, safe=_URI_SAFE)}"
        )

    serialize = to_uri

    @property
    def uri(self) -> str:
        return self.to_uri()

    @property
    def canonical_uri(self) -> str:
        return self.to_uri()

    def to_dict(self) -> dict[str, str]:
        return {
            "archive_id": str(self.archive_id),
            "kind": str(self.kind),
            "object_id": self.object_id,
        }

    def to_shorthand(self) -> str:
        """Same-archive shorthand: only the archive-local object id."""
        return self.object_id

    def to_legacy(self) -> EntityId:
        """Legacy reference payload (same-archive EntityId shorthand)."""
        return EntityId(self.object_id)

    def to_legacy_uri(self) -> str:
        return f"{LEGACY_ENTITY_URI_PREFIX}{quote(self.object_id, safe=_URI_SAFE)}"

    @classmethod
    def from_uri(cls, uri: str) -> ObjectRef:
        if not isinstance(uri, str) or not uri.startswith(ARCHIVE_URI_PREFIX):
            raise ValueError("ObjectRef URI must start with hellen://archive/")
        rest = uri[len(ARCHIVE_URI_PREFIX) :]
        parts = rest.split("/")
        if len(parts) != 3 or any(not part for part in parts):
            raise ValueError(
                "ObjectRef URI requires exactly archive_id/kind/object_id path segments"
            )
        archive_raw = unquote(parts[0])
        kind_raw = unquote(parts[1])
        object_raw = unquote(parts[2])
        return cls(
            archive_id=ArchiveId.parse(archive_raw),
            kind=_validate_kind(kind_raw),
            object_id=_validate_object_id(object_raw),
        )

    @classmethod
    def from_legacy(
        cls,
        entity_id: EntityId | str | Mapping[str, Any],
        archive_id: ArchiveId | str | None = None,
        kind: Kind | str | None = None,
        *,
        default_archive_id: ArchiveId | str | None = None,
        default_kind: Kind | str | None = None,
    ) -> ObjectRef:
        """Convert legacy EntityId/reference to a canonical ObjectRef.

        A legacy reference carries only an archive-local object id (same-archive
        shorthand). The archive id and kind are supplied by the owning archive
        context; omitted values fall back to the explicit legacy defaults.
        """
        if isinstance(entity_id, Mapping):
            raw = entity_id.get("object_id", entity_id.get("id", entity_id.get("target")))
            if raw is None:
                raise ValueError("legacy entity mapping requires object_id/id/target")
            legacy_id = str(raw)
        else:
            legacy_id = str(entity_id)
        if legacy_id.startswith(LEGACY_ENTITY_URI_PREFIX):
            legacy_id = unquote(legacy_id[len(LEGACY_ENTITY_URI_PREFIX) :])
        resolved_archive = archive_id
        if resolved_archive is None:
            resolved_archive = (
                default_archive_id
                if default_archive_id is not None
                else (DEFAULT_LEGACY_ARCHIVE_ID)
            )
        resolved_kind = kind
        if resolved_kind is None:
            resolved_kind = default_kind if default_kind is not None else DEFAULT_LEGACY_OBJECT_KIND
        return cls(
            archive_id=ArchiveId.parse(resolved_archive),
            kind=_validate_kind(resolved_kind),
            object_id=_validate_object_id(legacy_id),
        )

    @classmethod
    def from_entity(cls, entity: Any) -> ObjectRef:
        """Build canonical ObjectRef from an axis Entity (archive_id/kind/id)."""
        archive_id = getattr(entity, "archive_id", None)
        kind = getattr(entity, "kind", None)
        object_id = getattr(entity, "id", None)
        if archive_id is None or kind is None or object_id is None:
            raise ValueError("entity requires archive_id, kind and id")
        return cls(
            archive_id=ArchiveId.parse(archive_id),
            kind=_validate_kind(kind),
            object_id=_validate_object_id(str(object_id)),
        )

    @classmethod
    def same_archive(
        cls,
        archive_id: ArchiveId | str,
        kind: Kind | str,
        object_id: EntityId | str,
    ) -> ObjectRef:
        return cls(archive_id=archive_id, kind=kind, object_id=object_id)

    @classmethod
    def from_shorthand(
        cls,
        object_id: EntityId | str,
        *,
        archive_id: ArchiveId | str,
        kind: Kind | str,
    ) -> ObjectRef:
        return cls(archive_id=archive_id, kind=kind, object_id=object_id)

    @classmethod
    def parse(
        cls,
        value: ObjectRef | Mapping[str, Any] | Sequence[Any] | str,
        *,
        archive_id: ArchiveId | str | None = None,
        kind: Kind | str | None = None,
    ) -> ObjectRef:
        if isinstance(value, cls):
            return value
        if not isinstance(value, (str, Mapping, Sequence)) and hasattr(value, "archive_id"):
            return cls.from_entity(value)
        if isinstance(value, Mapping):
            raw_archive = value.get("archive_id", archive_id)
            raw_kind = value.get("kind", kind)
            raw_object = value.get("object_id", value.get("id"))
            if raw_archive is None or raw_kind is None or raw_object is None:
                raise ValueError("ObjectRef mapping requires archive_id/kind/object_id")
            return cls(archive_id=raw_archive, kind=raw_kind, object_id=raw_object)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            items = list(value)
            if len(items) != 3:
                raise ValueError("ObjectRef sequence requires exactly 3 items")
            return cls(archive_id=items[0], kind=items[1], object_id=items[2])
        if not isinstance(value, str) or not value:
            raise ValueError("ObjectRef requires a non-empty string or mapping")
        if value.startswith(ARCHIVE_URI_PREFIX):
            return cls.from_uri(value)
        if value.startswith(LEGACY_ENTITY_URI_PREFIX):
            return cls.from_legacy(value, archive_id=archive_id, kind=kind)
        if archive_id is not None and kind is not None:
            # Same-archive shorthand with explicit archive/kind context.
            return cls(archive_id=archive_id, kind=kind, object_id=value)
        raise ValueError(
            "ObjectRef string shorthand requires archive_id and kind context, "
            "or a hellen://archive/... URI"
        )

    from_dict = parse

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, payload: str) -> ObjectRef:
        raw = json.loads(payload)
        if not isinstance(raw, Mapping):
            raise ValueError("ObjectRef JSON must be an object")
        return cls.from_dict(raw)


class ArchiveCardStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"


ArchiveStatus = ArchiveCardStatus
CardStatus = ArchiveCardStatus


def _coerce_timestamp(value: datetime | str, *, what: str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{what} must be a non-empty timestamp")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError(f"{what} is not a valid ISO-8601 timestamp") from error
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValueError(f"{what} must be a timezone-aware datetime or ISO timestamp")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware")
    return parsed.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _validate_nonempty_text(value: Any, *, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-empty string")
    _require_no_controls(value, what=what)
    return value


def _validate_optional_text(value: Any, *, what: str) -> str | None:
    if value is None:
        return None
    return _validate_nonempty_text(value, what=what)


def _validate_nonnegative_int(value: Any, *, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{what} must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class ArchiveCard:
    """Catalog metadata card for an archive (not an object inside the archive)."""

    archive_id: ArchiveId | str
    title: str
    primary_type_id: str
    created_at: datetime | str
    description: str = ""
    type_version: str = "1"
    config_rev: int = 0
    owner: str = "local"
    tags: tuple[str, ...] = ()
    favorite: bool = False
    icon: str | None = None
    color: str | None = None
    status: ArchiveCardStatus | str = ArchiveCardStatus.ACTIVE
    updated_at: datetime | str | None = None
    last_opened_at: datetime | str | None = None
    object_count: int = 0
    storage_bytes: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "archive_id", ArchiveId.parse(self.archive_id))
        object.__setattr__(self, "title", _validate_nonempty_text(self.title, what="title"))
        if not isinstance(self.description, str):
            raise ValueError("description must be a string")
        _require_no_controls(self.description, what="description")
        type_id = _validate_nonempty_text(self.primary_type_id, what="primary_type_id")
        if TYPE_ID_RE.fullmatch(type_id) is None:
            raise ValueError(f"invalid primary_type_id {type_id!r}")
        object.__setattr__(self, "primary_type_id", type_id)
        type_version = _validate_nonempty_text(self.type_version, what="type_version")
        if any(ch.isspace() for ch in type_version):
            raise ValueError("type_version must not contain whitespace")
        object.__setattr__(self, "type_version", type_version)
        object.__setattr__(
            self,
            "config_rev",
            _validate_nonnegative_int(self.config_rev, what="config_rev"),
        )
        object.__setattr__(self, "owner", _validate_nonempty_text(self.owner, what="owner"))
        raw_tags = self.tags
        if isinstance(raw_tags, (str, bytes, bytearray)) or not isinstance(raw_tags, Sequence):
            raise ValueError("tags must be a sequence of non-empty strings")
        normalized_tags: list[str] = []
        for item in raw_tags:
            normalized_tags.append(_validate_nonempty_text(item, what="tag"))
        object.__setattr__(self, "tags", tuple(normalized_tags))
        if not isinstance(self.favorite, bool):
            raise ValueError("favorite must be a boolean")
        object.__setattr__(self, "icon", _validate_optional_text(self.icon, what="icon"))
        object.__setattr__(self, "color", _validate_optional_text(self.color, what="color"))
        if not isinstance(self.status, ArchiveCardStatus):
            try:
                object.__setattr__(self, "status", ArchiveCardStatus(self.status))
            except ValueError as error:
                raise ValueError(f"invalid archive card status: {self.status!r}") from error
        created_at = _coerce_timestamp(self.created_at, what="created_at")
        object.__setattr__(self, "created_at", created_at)
        if self.updated_at is None:
            updated_at = created_at
        else:
            updated_at = _coerce_timestamp(self.updated_at, what="updated_at")
        if updated_at < created_at:
            raise ValueError("updated_at cannot precede created_at")
        object.__setattr__(self, "updated_at", updated_at)
        if self.last_opened_at is None:
            last_opened = None
        else:
            last_opened = _coerce_timestamp(self.last_opened_at, what="last_opened_at")
            if last_opened < created_at:
                raise ValueError("last_opened_at cannot precede created_at")
        object.__setattr__(self, "last_opened_at", last_opened)
        object.__setattr__(
            self,
            "object_count",
            _validate_nonnegative_int(self.object_count, what="object_count"),
        )
        object.__setattr__(
            self,
            "storage_bytes",
            _validate_nonnegative_int(self.storage_bytes, what="storage_bytes"),
        )

    @property
    def type_id(self) -> str:
        """ADR-0012 alias for primary_type_id."""
        return self.primary_type_id

    @property
    def is_active(self) -> bool:
        return self.status is ArchiveCardStatus.ACTIVE

    @property
    def is_deleted(self) -> bool:
        return self.status is ArchiveCardStatus.DELETED

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_id": str(self.archive_id),
            "title": self.title,
            "description": self.description,
            "primary_type_id": self.primary_type_id,
            "type_version": self.type_version,
            "config_rev": self.config_rev,
            "owner": self.owner,
            "tags": list(self.tags),
            "favorite": self.favorite,
            "icon": self.icon,
            "color": self.color,
            "status": cast(ArchiveCardStatus, self.status).value,
            "created_at": _iso_z(cast(datetime, self.created_at)),
            "updated_at": _iso_z(cast(datetime, self.updated_at)),
            "last_opened_at": (
                None if self.last_opened_at is None else _iso_z(cast(datetime, self.last_opened_at))
            ),
            "object_count": self.object_count,
            "storage_bytes": self.storage_bytes,
        }

    serialize = to_dict

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ArchiveCard:
        if not isinstance(data, Mapping):
            raise ValueError("ArchiveCard data must be a mapping")
        archive_raw = data.get("archive_id", data.get("id"))
        if archive_raw is None:
            raise ValueError("ArchiveCard requires archive_id")
        title = data.get("title")
        if title is None:
            raise ValueError("ArchiveCard requires title")
        primary_raw = data.get("primary_type_id", data.get("type_id"))
        if primary_raw is None:
            raise ValueError("ArchiveCard requires primary_type_id")
        created_raw = data.get("created_at")
        if created_raw is None:
            raise ValueError("ArchiveCard requires created_at")
        raw_tags = data.get("tags", ())
        if isinstance(raw_tags, (str, bytes, bytearray)):
            raise ValueError("ArchiveCard tags must be a sequence")
        return cls(
            archive_id=ArchiveId.parse(archive_raw),
            title=title,
            description=data.get("description", ""),
            primary_type_id=primary_raw,
            type_version=data.get("type_version", "1"),
            config_rev=data.get("config_rev", 0),
            owner=data.get("owner", "local"),
            tags=tuple(raw_tags),
            favorite=data.get("favorite", False),
            icon=data.get("icon"),
            color=data.get("color"),
            status=data.get("status", ArchiveCardStatus.ACTIVE),
            created_at=created_raw,
            updated_at=data.get("updated_at"),
            last_opened_at=data.get("last_opened_at"),
            object_count=data.get("object_count", 0),
            storage_bytes=data.get("storage_bytes", 0),
        )

    parse = from_dict

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, payload: str) -> ArchiveCard:
        raw = json.loads(payload)
        if not isinstance(raw, Mapping):
            raise ValueError("ArchiveCard JSON must be an object")
        return cls.from_dict(raw)

    def with_updates(self, **changes: Any) -> ArchiveCard:
        """Return a validated copy changing only mutable user/lifecycle fields."""
        immutable = {"archive_id", "created_at"}
        derived = {"object_count", "storage_bytes"}
        mutable = {
            "title",
            "description",
            "primary_type_id",
            "type_version",
            "config_rev",
            "owner",
            "tags",
            "favorite",
            "icon",
            "color",
            "status",
            "updated_at",
            "last_opened_at",
        }
        unknown = set(changes) - immutable - derived - mutable
        if unknown:
            raise ValueError(f"unknown ArchiveCard fields: {sorted(unknown)}")
        normalized: dict[str, Any] = {}
        for key, value in changes.items():
            if key in immutable:
                current = getattr(self, key)
                if key == "archive_id":
                    candidate_archive = ArchiveId.parse(value)
                    if candidate_archive != current:
                        raise ValueError("ArchiveCard.archive_id is immutable")
                else:
                    candidate_time = _coerce_timestamp(value, what=key)
                    if candidate_time != current:
                        raise ValueError("ArchiveCard.created_at is immutable")
                continue
            if key in derived:
                if value != getattr(self, key):
                    raise ValueError(f"ArchiveCard.{key} is derived; use with_stats()")
                continue
            normalized[key] = value
        return replace(self, **normalized)

    update = with_updates

    def with_stats(
        self,
        *,
        object_count: int | None = None,
        storage_bytes: int | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        changes: dict[str, Any] = {}
        if object_count is not None:
            changes["object_count"] = object_count
        if storage_bytes is not None:
            changes["storage_bytes"] = storage_bytes
        if updated_at is not None:
            changes["updated_at"] = updated_at
        return replace(self, **changes)

    update_stats = with_stats
    with_derived_stats = with_stats

    def with_status(
        self,
        status: ArchiveCardStatus | str,
        *,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        changes: dict[str, Any] = {"status": status}
        if updated_at is not None:
            changes["updated_at"] = updated_at
        return self.with_updates(**changes)


CARD_IMMUTABLE_FIELDS = frozenset({"archive_id", "created_at"})
CARD_DERIVED_FIELDS = frozenset({"object_count", "storage_bytes"})
CARD_MUTABLE_FIELDS = frozenset(
    {field.name for field in fields(ArchiveCard)} - CARD_IMMUTABLE_FIELDS - CARD_DERIVED_FIELDS
)


__all__ = [
    "ARCHIVE_ID_MAX_LENGTH",
    "ARCHIVE_ID_RE",
    "ARCHIVE_URI_PREFIX",
    "CARD_DERIVED_FIELDS",
    "CARD_IMMUTABLE_FIELDS",
    "CARD_MUTABLE_FIELDS",
    "DEFAULT_ARCHIVE_ID",
    "DEFAULT_LEGACY_ARCHIVE_ID",
    "DEFAULT_LEGACY_OBJECT_KIND",
    "LEGACY_ARCHIVE_ID",
    "LEGACY_ENTITY_URI_PREFIX",
    "LEGACY_OBJECT_KIND",
    "OBJECT_ID_MAX_LENGTH",
    "TYPE_ID_RE",
    "ArchiveCard",
    "ArchiveCardStatus",
    "ArchiveId",
    "ArchiveStatus",
    "CardStatus",
    "ObjectRef",
]
