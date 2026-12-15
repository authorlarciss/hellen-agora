"""DTO archive type manifest: namespace, type, kinds и оси.

Манифест — данные. Он не выбирает физический storage и не содержит
исполняемого кода: загрузка и проверка контракта — в registry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

#: Ecosystem namespace: `hellen` — first-party, `acme`/`com.acme` — third-party.
NAMESPACE_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")

#: Локальный id типа/kind/axis внутри namespace.
LOCAL_ID_RE = re.compile(r"[a-z][a-z0-9_]*")

#: Контракт archive.type manifest/registry.
ARCHIVE_TYPE_CONTRACT = "1"
ARCHIVE_TYPE_CONTRACT_RANGE = ">=1,<2"


@dataclass(frozen=True, slots=True)
class ArchiveTypeManifest:
    """Описание archive type plugin.

    `namespace` задаёт ecosystem-префикс, `type_id` — локальное имя типа.
    Канонический type: `<namespace>.<type_id>`; kind/axis получают этот
    префикс при регистрации в Agora.
    """

    namespace: str
    type_id: str
    version: str = "1"
    requires_contract: str = ARCHIVE_TYPE_CONTRACT_RANGE
    object_kinds: tuple[str, ...] = ()
    axis_ids: tuple[str, ...] = ()
    description: str = ""
    first_party: bool = False

    def __post_init__(self) -> None:
        if NAMESPACE_RE.fullmatch(self.namespace) is None:
            raise ValueError(f"invalid namespace {self.namespace!r}")
        if LOCAL_ID_RE.fullmatch(self.type_id) is None:
            raise ValueError(f"invalid type_id {self.type_id!r}")
        if self.namespace == "hellen" and not self.first_party:
            raise ValueError("namespace 'hellen' is reserved for first-party plugins")
        if not self.version.strip():
            raise ValueError("archive type version must be non-empty")
        if not self.requires_contract.strip():
            raise ValueError("archive type requires_contract must be non-empty")
        if not isinstance(self.first_party, bool):
            raise ValueError("first_party must be a boolean")

        object_kinds = tuple(self.object_kinds)
        if any(LOCAL_ID_RE.fullmatch(kind) is None for kind in object_kinds):
            raise ValueError("object kind must be a local lower-case id")
        if len(set(object_kinds)) != len(object_kinds):
            raise ValueError("duplicate object kind")
        axis_ids = tuple(self.axis_ids)
        if any(LOCAL_ID_RE.fullmatch(axis) is None for axis in axis_ids):
            raise ValueError("axis id must be a local lower-case id")
        if len(set(axis_ids)) != len(axis_ids):
            raise ValueError("duplicate axis id")
        object.__setattr__(self, "object_kinds", object_kinds)
        object.__setattr__(self, "axis_ids", axis_ids)

    @property
    def canonical_type(self) -> str:
        """`<namespace>.<type_id>`."""
        return f"{self.namespace}.{self.type_id}"

    @property
    def canonical_axis_ids(self) -> tuple[str, ...]:
        return tuple(self.canonical_axis(axis_id) for axis_id in self.axis_ids)

    @property
    def canonical_kind_ids(self) -> tuple[str, ...]:
        return tuple(self.canonical_kind(kind) for kind in self.object_kinds)

    def canonical_kind(self, kind: str) -> str:
        """`<type>.<kind>` для локального kind."""
        if LOCAL_ID_RE.fullmatch(kind) is None:
            raise ValueError(f"invalid object kind {kind!r}")
        return f"{self.canonical_type}.{kind}"

    def canonical_axis(self, axis_id: str) -> str:
        """`<type>.<axis>` для локального axis id."""
        if LOCAL_ID_RE.fullmatch(axis_id) is None:
            raise ValueError(f"invalid axis id {axis_id!r}")
        return f"{self.canonical_type}.{axis_id}"


class ArchiveActor(StrEnum):
    """Кто выполняет команду archive engine."""

    USER = "user"
    AGENT = "agent"
    TOOL = "tool"


class ArchiveScope(StrEnum):
    """Базовые scopes команд archive engine."""

    READ = "archive.read"
    WRITE = "archive.write"
    APPEND = "archive.append"
    DELETE = "archive.delete"


class ArchiveValidationError(ValueError):
    """Manifest/kind/axis validation failed before storage."""


class ArchivePermissionError(PermissionError):
    """Actor не имеет нужного scope."""


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Контекст команды: actor и scopes; identity проверяется Agora."""

    actor: ArchiveActor
    scopes: frozenset[ArchiveScope] = frozenset()
    subject_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.actor, ArchiveActor):
            object.__setattr__(self, "actor", ArchiveActor(self.actor))
        try:
            scopes = frozenset(ArchiveScope(scope) for scope in self.scopes)
        except ValueError as error:
            raise ValueError(f"unknown archive scope: {error}") from error
        object.__setattr__(self, "scopes", scopes)
        if self.subject_id is not None and not self.subject_id.strip():
            raise ValueError("subject_id must be non-empty or None")

    def allows(self, scope: ArchiveScope) -> bool:
        return scope in self.scopes

    def require(self, scope: ArchiveScope) -> None:
        if not self.allows(scope):
            raise ArchivePermissionError(f"actor {self.actor.value!r} lacks scope {scope.value!r}")


__all__ = [
    "ARCHIVE_TYPE_CONTRACT",
    "ARCHIVE_TYPE_CONTRACT_RANGE",
    "LOCAL_ID_RE",
    "NAMESPACE_RE",
    "ArchiveActor",
    "ArchivePermissionError",
    "ArchiveScope",
    "ArchiveTypeManifest",
    "ArchiveValidationError",
    "CommandContext",
]
