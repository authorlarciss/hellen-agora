"""DTO archive type manifest: namespace, type, kinds и оси.

Манифест — данные. Он не выбирает физический storage и не содержит
исполняемого кода: загрузка и проверка контракта — в registry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import StrEnum

from hellen_axis.psi.contracts.alpha import (
    AxisDefinition,
    AxisKind,
    Kind,
    KindPolicy,
    OnDelete,
    RefArchiveScope,
    RefClass,
)

from hellen_agora.alpha.public.identity import (
    ArchiveCard,
    ArchiveCardStatus,
    ArchiveId,
    ArchiveStatus,
    ObjectRef,
)

#: Ecosystem namespace: `hellen` — first-party, `acme`/`com.acme` — third-party.
NAMESPACE_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")

#: Локальный id типа/kind/axis внутри namespace.
LOCAL_ID_RE = re.compile(r"[a-z][a-z0-9_]*")

#: Контракт archive.type manifest/registry.
ARCHIVE_TYPE_CONTRACT = "1"
ARCHIVE_TYPE_CONTRACT_RANGE = ">=1,<2"

#: Global core parent relation (ADR-0013): available to every kind.
CORE_PARENT_AXIS_NAME = "core.parent"
CORE_PARENT_AXIS = AxisDefinition(
    name=CORE_PARENT_AXIS_NAME,
    kind=AxisKind.REFERENCE,
    multi=True,
    target=None,
    ref_class=RefClass.HARD,
    ref_archive_scope=RefArchiveScope.ANY,
    on_delete=OnDelete.RESTRICT,
    description="Core parent DAG relation: multi-parent, any kind, cross-archive.",
)
CORE_PARENT = CORE_PARENT_AXIS
CORE_AXES: tuple[AxisDefinition, ...] = (CORE_PARENT_AXIS,)
CORE_AXIS_NAMES: frozenset[str] = frozenset({CORE_PARENT_AXIS_NAME})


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
    axes: tuple[AxisDefinition, ...] = ()
    kind_policies: tuple[KindPolicy, ...] = ()
    description: str = ""
    first_party: bool = False
    dynamic_kinds: bool = False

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
        if not isinstance(self.dynamic_kinds, bool):
            raise ValueError("dynamic_kinds must be a boolean")

        object_kinds = tuple(self.object_kinds)
        if any(LOCAL_ID_RE.fullmatch(kind) is None for kind in object_kinds):
            raise ValueError("object kind must be a local lower-case id")
        if len(set(object_kinds)) != len(object_kinds):
            raise ValueError("duplicate object kind")
        axes = tuple(self.axes)
        axis_names: list[str] = []
        for axis in axes:
            if not isinstance(axis, AxisDefinition):
                raise ValueError("axes must contain AxisDefinition")
            if axis.name == "kind":
                raise ValueError("axis 'kind' is built-in and cannot be declared")
            if LOCAL_ID_RE.fullmatch(axis.name) is None:
                raise ValueError(f"manifest axis {axis.name!r} must be a local lower-case id")
            axis_names.append(axis.name)
        if len(set(axis_names)) != len(axis_names):
            raise ValueError("duplicate axis definition")

        axis_ids = tuple(self.axis_ids)
        if any(LOCAL_ID_RE.fullmatch(axis) is None for axis in axis_ids):
            raise ValueError("axis id must be a local lower-case id")
        if len(set(axis_ids)) != len(axis_ids):
            raise ValueError("duplicate axis id")
        if axes:
            if axis_ids and set(axis_ids) != set(axis_names):
                raise ValueError("axis_ids must match axes names")
            axis_ids = tuple(axis_names)

        policies = tuple(self.kind_policies)
        policy_kinds: list[str] = []
        for policy in policies:
            if not isinstance(policy, KindPolicy):
                raise ValueError("kind_policies must contain KindPolicy")
            kind_name = str(policy.kind)
            if LOCAL_ID_RE.fullmatch(kind_name) is None:
                raise ValueError(f"manifest kind policy {kind_name!r} must be local")
            if kind_name not in object_kinds:
                raise ValueError(f"kind policy {kind_name!r} is not declared in object_kinds")
            policy_kinds.append(kind_name)
        if len(set(policy_kinds)) != len(policy_kinds):
            raise ValueError("duplicate kind policy")

        object.__setattr__(self, "object_kinds", object_kinds)
        object.__setattr__(self, "axis_ids", axis_ids)
        object.__setattr__(self, "axes", axes)
        object.__setattr__(self, "kind_policies", policies)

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

    @property
    def canonical_axes(self) -> tuple[AxisDefinition, ...]:
        return tuple(replace(axis, name=self.canonical_axis(axis.name)) for axis in self.axes)

    @property
    def canonical_kind_policies(self) -> tuple[KindPolicy, ...]:
        return tuple(
            replace(policy, kind=Kind(self.canonical_kind(str(policy.kind))))
            for policy in self.kind_policies
        )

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


@dataclass(frozen=True, slots=True, init=False)
class DynamicKindSpec:
    """Template-defined dynamic kind archive.type plugin.

    `kind` — локальное имя kind; canonical kind вычисляется как
    `<namespace>.<type_id>.<local_kind>`. Оси spec локальные и получают
    canonical namespace `<canonical_kind>.<local_axis>`; kind_policies
    должны ссылаться на этот же локальный kind.
    """

    kind: str
    version: str | None
    template_id: str | None
    axes: tuple[AxisDefinition, ...]
    kind_policies: tuple[KindPolicy, ...]

    def __init__(
        self,
        kind: str | None = None,
        *,
        name: str | None = None,
        version: str | None = None,
        template_id: str | None = None,
        axes: tuple[AxisDefinition, ...] = (),
        kind_policies: tuple[KindPolicy, ...] = (),
    ) -> None:
        if kind is None and name is None:
            raise ValueError("dynamic kind spec requires local kind name")
        if kind is not None and name is not None and kind != name:
            raise ValueError("dynamic kind spec kind/name mismatch")
        resolved_kind = kind if kind is not None else name
        assert resolved_kind is not None
        if not isinstance(resolved_kind, str) or LOCAL_ID_RE.fullmatch(resolved_kind) is None:
            raise ValueError(f"invalid dynamic kind {resolved_kind!r}")
        if version is not None and (
            not isinstance(version, str) or not version.strip() or version != version.strip()
        ):
            raise ValueError("dynamic kind version must be a non-empty trimmed string or None")
        if template_id is not None and (
            not isinstance(template_id, str)
            or not template_id.strip()
            or template_id != template_id.strip()
        ):
            raise ValueError("template_id must be a non-empty trimmed string or None")
        normalized_axes = tuple(axes)
        axis_names: list[str] = []
        for axis in normalized_axes:
            if not isinstance(axis, AxisDefinition):
                raise ValueError("axes must contain AxisDefinition")
            if axis.name == "kind":
                raise ValueError("axis 'kind' is built-in and cannot be declared")
            if LOCAL_ID_RE.fullmatch(axis.name) is None:
                raise ValueError(f"dynamic kind axis {axis.name!r} must be a local lower-case id")
            axis_names.append(axis.name)
        if len(set(axis_names)) != len(axis_names):
            raise ValueError("duplicate dynamic kind axis definition")
        policies = tuple(kind_policies)
        for policy in policies:
            if not isinstance(policy, KindPolicy):
                raise ValueError("kind_policies must contain KindPolicy")
            policy_kind = str(policy.kind)
            if LOCAL_ID_RE.fullmatch(policy_kind) is None:
                raise ValueError(f"dynamic kind policy {policy_kind!r} must be local")
            if policy_kind != resolved_kind:
                raise ValueError(
                    f"dynamic kind policy {policy_kind!r} must target {resolved_kind!r}"
                )
        object.__setattr__(self, "kind", resolved_kind)
        object.__setattr__(self, "version", version)
        object.__setattr__(self, "template_id", template_id)
        object.__setattr__(self, "axes", normalized_axes)
        object.__setattr__(self, "kind_policies", policies)

    @property
    def name(self) -> str:
        """Алиас локального имени kind."""
        return self.kind

    @property
    def local_kind(self) -> str:
        return self.kind

    def canonical_kind(self, canonical_type: str) -> str:
        """`<namespace>.<type_id>.<local_kind>`."""
        return f"{canonical_type}.{self.kind}"

    def canonical_axes(self, canonical_kind: str) -> tuple[AxisDefinition, ...]:
        """Canonical dynamic axes: `<canonical_kind>.<local_axis>`."""
        return tuple(replace(axis, name=f"{canonical_kind}.{axis.name}") for axis in self.axes)

    def canonical_kind_policies(self, canonical_kind: str) -> tuple[KindPolicy, ...]:
        """Kind policies с canonical dynamic kind."""
        return tuple(replace(policy, kind=Kind(canonical_kind)) for policy in self.kind_policies)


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
    "CORE_AXES",
    "CORE_AXIS_NAMES",
    "CORE_PARENT",
    "CORE_PARENT_AXIS",
    "CORE_PARENT_AXIS_NAME",
    "LOCAL_ID_RE",
    "NAMESPACE_RE",
    "ArchiveActor",
    "ArchivePermissionError",
    "ArchiveScope",
    "ArchiveTypeManifest",
    "ArchiveValidationError",
    "CommandContext",
    "DynamicKindSpec",
    "ObjectRef",
    "ArchiveStatus",
    "ArchiveId",
    "ArchiveCardStatus",
    "ArchiveCard",
]
