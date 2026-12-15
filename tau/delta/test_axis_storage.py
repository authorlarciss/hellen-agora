"""tau/delta: адаптер archive engine к hellen-storage IStorageEngine."""

from __future__ import annotations

from datetime import UTC, datetime

from hellen_axis.psi.contracts.alpha import Actor, Entity, EntityId, Kind, Provenance, Query
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.psi.contracts.delta import StorageAdapter

PROVENANCE = Provenance(actor=Actor.USER, source="test", at=datetime(2026, 1, 1, tzinfo=UTC))


def entity(entity_id: str = "e-1") -> Entity:
    return Entity(id=EntityId(entity_id), kind=Kind("note"), provenance=PROVENANCE)


async def test_adapter_delegates_to_axis_storage() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = StorageAdapter(raw)
    assert await adapter.put(entity()) == []
    stored = await adapter.get(EntityId("e-1"))
    assert stored is not None and stored.id == EntityId("e-1")
    assert await adapter.fetch_many((EntityId("e-1"), EntityId("missing"))) == (stored,)
    assert await adapter.count() == 1
    assert len(await adapter.list()) == 1
    result = await adapter.query(Query())
    assert result.ids == (EntityId("e-1"),)
