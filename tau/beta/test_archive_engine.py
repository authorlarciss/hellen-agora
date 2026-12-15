"""tau/beta: базовый archive engine поверх axis storage."""

from __future__ import annotations

from datetime import UTC, datetime

from hellen_axis.psi.contracts.alpha import Actor, Entity, EntityId, Kind, Provenance
from hellen_axis.psi.contracts.delta import DeltaResolver

from hellen_agora.delta.public.axis_storage import AxisStorageAdapter
from hellen_agora.psi.contracts.alpha import ArchiveTypeManifest
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

PROVENANCE = Provenance(actor=Actor.USER, source="test", at=datetime(2026, 1, 1, tzinfo=UTC))


async def test_engine_registry_and_storage() -> None:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("note",),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    engine = ArchiveEngine(registry, AxisStorageAdapter(DeltaResolver().make_memory_storage()))
    assert [item.canonical_type for item in engine.types] == ["hellen.agent"]
    assert engine.type("hellen.agent").canonical_kind("note") == "hellen.agent.note"

    item = Entity(id=EntityId("e-1"), kind=Kind("note"), provenance=PROVENANCE)
    assert await engine.put(item) == []
    stored = await engine.get(EntityId("e-1"))
    assert stored is not None and stored.rev == 1
    assert stored.id == item.id and stored.kind == item.kind
    assert stored.facets == item.facets
    assert await engine.count() == 1
    assert len(await engine.list()) == 1
    fetched = await engine.fetch_many((EntityId("e-1"),))
    assert len(fetched) == 1 and fetched[0].id == item.id
