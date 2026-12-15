"""DTO отказа archive.type плагина."""

from __future__ import annotations

from dataclasses import dataclass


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


__all__ = ["RejectedPlugin"]
