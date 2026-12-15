"""Публичный API модуля delta: адаптер к hellen-storage."""

from __future__ import annotations

from hellen_agora.delta.public.axis_storage import AxisStorageAdapter as AxisStorageAdapter
from hellen_agora.delta.public.axis_storage import StorageAdapter as StorageAdapter

__all__ = ["AxisStorageAdapter", "StorageAdapter"]
