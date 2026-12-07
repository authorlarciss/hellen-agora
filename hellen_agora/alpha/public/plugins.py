"""DTO продукта: вид плагина и его манифест как данные."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PluginKind(StrEnum):
    """Что именно поставляет плагин."""

    PROVIDER = "provider"
    STORAGE = "storage"
    SOURCE = "source"
    ANALYZER = "analyzer"


@dataclass(frozen=True, slots=True)
class PluginManifest:
    """То, что возвращает точка входа плагина.

    `factory` получает настройки из конфига продукта и возвращает готовый
    объект: для `provider` — `IProvider` из модели, для `storage` —
    `IStorageEngine`, и так далее.
    """

    name: str
    kind: PluginKind
    requires_contract: str
    factory: Callable[[Mapping[str, Any]], Any] = field(repr=False)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("plugin name must be non-empty")
        if not self.requires_contract.strip():
            raise ValueError("plugin requires_contract must be non-empty")
        if not isinstance(self.kind, PluginKind):
            object.__setattr__(self, "kind", PluginKind(self.kind))

    def describe(self) -> str:
        return f"{self.name} ({self.kind.value}, contract {self.requires_contract})"


@dataclass(frozen=True, slots=True)
class RejectedPlugin:
    """Плагин, который найден, но не может быть использован."""

    name: str
    kind: str
    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("rejected plugin reason must be non-empty")

    def describe(self) -> str:
        return f"{self.name} ({self.kind}): {self.reason}"


__all__ = ["PluginKind", "PluginManifest", "RejectedPlugin"]
