"""Публичный резолвер модуля delta: встроенные плагины."""

from __future__ import annotations

from hellen_agora.psi.contracts.alpha import PluginManifest


class AgoraResolver:
    """Фабрика встроенных модулей продукта."""

    def builtin_manifests(self) -> tuple[PluginManifest, ...]:
        """Встроенные provider/storage-плагины."""
        from hellen_agora.delta._internal.builtin import builtin_manifests

        return builtin_manifests()


__all__ = ["AgoraResolver"]
