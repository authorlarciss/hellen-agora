"""Реестр archive.type плагинов: namespace, manifest, contract gate."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import Any, Protocol

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from hellen_agora.psi.contracts.alpha import (
    ARCHIVE_TYPE_CONTRACT,
    ARCHIVE_TYPE_CONTRACT_RANGE,
    ArchiveTypeManifest,
    RejectedPlugin,
)

#: Entry point group для archive.type плагинов.
ARCHIVE_TYPE_ENTRY_GROUP = "hellen.archive.type"


class EntryPointLike(Protocol):
    """Минимум, который нужен от `importlib.metadata.EntryPoint`."""

    @property
    def name(self) -> str: ...

    @property
    def group(self) -> str: ...

    def load(self) -> Any: ...


class UnknownArchiveTypeError(LookupError):
    """Archive type не найден или отклонён."""


class ArchiveTypeDisabledError(UnknownArchiveTypeError):
    """Archive type найден, но выключен lifecycle-политикой."""


@dataclass(frozen=True, slots=True)
class ArchiveTypeRegistryState:
    """Результат обнаружения archive.type плагинов."""

    available: tuple[ArchiveTypeManifest, ...]
    rejected: tuple[RejectedPlugin, ...]


def discover_archive_types(
    entry_points_iter: Iterable[EntryPointLike] | None = None,
    *,
    core_contract: str = ARCHIVE_TYPE_CONTRACT,
    product_range: str = ARCHIVE_TYPE_CONTRACT_RANGE,
    builtins: Iterable[ArchiveTypeManifest] = (),
) -> ArchiveTypeRegistryState:
    """Найти archive.type плагины и проверить namespace/contract."""
    points = list(entry_points_iter) if entry_points_iter is not None else _installed_points()
    available: list[ArchiveTypeManifest] = []
    rejected: list[RejectedPlugin] = []
    seen: set[str] = set()
    seen_points: set[str] = set()

    for manifest in builtins:
        reason = _accept(manifest, seen, core_contract, product_range)
        if reason is not None:
            rejected.append(RejectedPlugin(manifest.canonical_type, "archive_type", reason))
            continue
        available.append(manifest)

    for point in points:
        if point.group != ARCHIVE_TYPE_ENTRY_GROUP:
            continue
        if point.name in seen_points:
            rejected.append(RejectedPlugin(point.name, "archive_type", "duplicate entry point"))
            continue
        seen_points.add(point.name)
        try:
            loaded = point.load()
            resolved = _as_manifest(loaded, point.name)
        except Exception as error:  # плагин не должен ронять продукт
            rejected.append(RejectedPlugin(point.name, "archive_type", f"import failed: {error!r}"))
            continue
        if isinstance(resolved, RejectedPlugin):
            rejected.append(resolved)
            continue
        manifest = resolved
        if manifest.canonical_type in seen:
            rejected.append(
                RejectedPlugin(manifest.canonical_type, "archive_type", "duplicate archive type")
            )
            continue
        seen.add(manifest.canonical_type)
        reason = _compatibility_error(manifest.requires_contract, core_contract, product_range)
        if reason is not None:
            rejected.append(RejectedPlugin(manifest.canonical_type, "archive_type", reason))
            continue
        available.append(manifest)

    available.sort(key=lambda item: item.canonical_type)
    rejected.sort(key=lambda item: (item.kind, item.name))
    return ArchiveTypeRegistryState(tuple(available), tuple(rejected))


def _installed_points() -> list[EntryPoint]:
    return list(entry_points(group=ARCHIVE_TYPE_ENTRY_GROUP))


def _accept(
    manifest: ArchiveTypeManifest,
    seen: set[str],
    core_contract: str,
    product_range: str,
) -> str | None:
    if manifest.canonical_type in seen:
        return "duplicate archive type"
    seen.add(manifest.canonical_type)
    return _compatibility_error(manifest.requires_contract, core_contract, product_range)


def _as_manifest(loaded: Any, name: str) -> ArchiveTypeManifest | RejectedPlugin:
    if isinstance(loaded, ArchiveTypeManifest):
        return loaded
    if callable(loaded):
        try:
            loaded = loaded()
        except Exception as error:
            return RejectedPlugin(name, "archive_type", f"manifest factory failed: {error!r}")
    if isinstance(loaded, ArchiveTypeManifest):
        return loaded
    if isinstance(loaded, Mapping):
        return _from_mapping(loaded, name)
    return RejectedPlugin(name, "archive_type", "entry point must return ArchiveTypeManifest")


def _from_mapping(data: Mapping[str, Any], name: str) -> ArchiveTypeManifest | RejectedPlugin:
    namespace = data.get("namespace")
    type_id = data.get("type_id")
    requires = data.get("requires_contract", ARCHIVE_TYPE_CONTRACT_RANGE)
    version = data.get("version", "1")
    if not isinstance(namespace, str) or not isinstance(type_id, str):
        return RejectedPlugin(name, "archive_type", "manifest requires namespace and type_id")
    if not isinstance(requires, str) or not isinstance(version, str):
        return RejectedPlugin(name, "archive_type", "manifest version/requires must be strings")
    try:
        object_kinds = data.get("object_kinds", ())
        axis_ids = data.get("axis_ids", ())
        axes = data.get("axes", ())
        kind_policies = data.get("kind_policies", ())
        if not isinstance(object_kinds, (list, tuple)) or not isinstance(axis_ids, (list, tuple)):
            raise ValueError("object_kinds/axis_ids must be sequences")
        if not isinstance(axes, (list, tuple)) or not isinstance(kind_policies, (list, tuple)):
            raise ValueError("axes/kind_policies must be sequences")
        return ArchiveTypeManifest(
            namespace=namespace,
            type_id=type_id,
            version=version,
            requires_contract=requires,
            object_kinds=tuple(str(item) for item in object_kinds),
            axis_ids=tuple(str(item) for item in axis_ids),
            axes=tuple(axes),
            kind_policies=tuple(kind_policies),
            description=str(data.get("description", "")),
            first_party=_first_party(data.get("first_party", False)),
        )
    except (TypeError, ValueError) as error:
        return RejectedPlugin(name, "archive_type", f"invalid manifest: {error}")


def _first_party(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("first_party must be a boolean")
    return value


def _compatibility_error(
    requires_contract: str, core_contract: str, product_range: str
) -> str | None:
    try:
        specifier = SpecifierSet(requires_contract)
    except InvalidSpecifier:
        return f"invalid requires_contract {requires_contract!r}"
    if core_contract not in specifier:
        return f"requires contract {requires_contract}, kernel provides {core_contract}"
    if core_contract not in SpecifierSet(product_range):
        return f"kernel contract {core_contract} is outside product range {product_range}"
    return None


class ArchiveTypeRegistry:
    """Найденные archive.type manifests: поиск и список."""

    def __init__(
        self,
        entry_points_iter: Iterable[EntryPointLike] | None = None,
        *,
        core_contract: str = ARCHIVE_TYPE_CONTRACT,
        product_range: str = ARCHIVE_TYPE_CONTRACT_RANGE,
        builtins: Iterable[ArchiveTypeManifest] = (),
    ) -> None:
        self._state = discover_archive_types(
            entry_points_iter,
            core_contract=core_contract,
            product_range=product_range,
            builtins=builtins,
        )
        self._disabled: set[str] = set()

    @property
    def available(self) -> tuple[ArchiveTypeManifest, ...]:
        return tuple(
            item for item in self._state.available if item.canonical_type not in self._disabled
        )

    @property
    def disabled(self) -> tuple[ArchiveTypeManifest, ...]:
        return tuple(
            item for item in self._state.available if item.canonical_type in self._disabled
        )

    @property
    def rejected(self) -> tuple[RejectedPlugin, ...]:
        return self._state.rejected

    def disable(self, canonical_type: str) -> ArchiveTypeManifest:
        manifest = self.get(canonical_type)
        self._disabled.add(canonical_type)
        return manifest

    def enable(self, canonical_type: str) -> ArchiveTypeManifest:
        if canonical_type not in self._disabled:
            raise UnknownArchiveTypeError(f"archive type {canonical_type!r} is not disabled")
        manifest = self._find(canonical_type)
        self._disabled.discard(canonical_type)
        return manifest

    def get(self, canonical_type: str) -> ArchiveTypeManifest:
        manifest = self._find(canonical_type)
        if canonical_type in self._disabled:
            raise ArchiveTypeDisabledError(f"archive type {canonical_type!r} is disabled")
        return manifest

    def _find(self, canonical_type: str) -> ArchiveTypeManifest:
        for manifest in self._state.available:
            if manifest.canonical_type == canonical_type:
                return manifest
        reasons = {item.name: item.reason for item in self._state.rejected}
        if canonical_type in reasons:
            raise UnknownArchiveTypeError(
                f"archive type {canonical_type!r} rejected: {reasons[canonical_type]}"
            )
        raise UnknownArchiveTypeError(f"archive type {canonical_type!r} not found")

    def by_namespace(self, namespace: str) -> tuple[ArchiveTypeManifest, ...]:
        return tuple(manifest for manifest in self.available if manifest.namespace == namespace)


__all__ = [
    "ARCHIVE_TYPE_ENTRY_GROUP",
    "EntryPointLike",
    "ArchiveTypeDisabledError",
    "ArchiveTypeRegistry",
    "ArchiveTypeRegistryState",
    "UnknownArchiveTypeError",
    "discover_archive_types",
]
