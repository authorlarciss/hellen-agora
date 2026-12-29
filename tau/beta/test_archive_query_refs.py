"""tau/beta: ArchiveEngine.query_refs canonical ObjectRef query window."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    Entity,
    EntityId,
    Filter,
    Kind,
    KindPolicy,
    MutationMode,
    Operator,
    Provenance,
    Query,
    QueryResult,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
    ObjectRef,
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

NOW = datetime(2026, 2, 5, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
NOTE_KIND = Kind("hellen.test.note")
REF_KIND = Kind("hellen.test.ref")
WRITER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND, ArchiveScope.DELETE}),
)

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("note", "ref"),
    axes=(AxisDefinition(name="title", kind=AxisKind.TEXT),),
    kind_policies=(
        KindPolicy(
            kind=Kind("note"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
        KindPolicy(
            kind=Kind("ref"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
    ),
)


def _storage() -> StorageAdapter:
    return StorageAdapter(StorageResolver().make_memory_storage())


def _engine(
    storage: StorageAdapter,
    *,
    archive_id: str = "arc-a",
) -> ArchiveEngine:
    return ArchiveEngine(
        ArchiveTypeRegistry([], builtins=[MANIFEST]),
        storage,
        clock=lambda: NOW,
        archive_id=archive_id,
    )


def _entity(
    entity_id: str,
    *,
    archive_id: str = "arc-a",
    kind: Kind = NOTE_KIND,
    title: str = "Title",
) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=kind,
        provenance=PROVENANCE,
        facets={"hellen.test.title": (TextValue(value=title),)},
        archive_id=archive_id,
    )


async def _put(engine: ArchiveEngine, entity: Entity) -> None:
    assert await engine.put(entity, WRITER) == []


def _ref(archive_id: str, kind: Kind, entity_id: str) -> ObjectRef:
    return ObjectRef(archive_id=archive_id, kind=kind, object_id=entity_id)


async def test_query_refs_canonical_refs_and_filter_window() -> None:
    storage = _storage()
    engine = _engine(storage)
    await _put(engine, _entity("a", title="Alpha"))
    await _put(engine, _entity("b", title="Beta"))
    await _put(engine, _entity("c", title="Gamma", kind=REF_KIND))

    refs = await engine.query_refs(Query())
    assert refs == (
        _ref("arc-a", NOTE_KIND, "a"),
        _ref("arc-a", NOTE_KIND, "b"),
        _ref("arc-a", REF_KIND, "c"),
    )
    assert await engine.query_objects(Query()) == refs
    assert all(isinstance(item, ObjectRef) for item in refs)

    filtered = await engine.query_refs(
        Query(
            all=(
                Filter(
                    axis="hellen.test.title",
                    op=Operator.CONTAINS,
                    values=("Beta",),
                ),
            )
        )
    )
    assert filtered == (_ref("arc-a", NOTE_KIND, "b"),)

    by_kind = await engine.query_refs(
        Query(all=(Filter(axis="kind", op=Operator.ANY_OF, values=("hellen.test.ref",)),))
    )
    assert by_kind == (_ref("arc-a", REF_KIND, "c"),)


async def test_query_refs_preserves_pagination_order_and_window() -> None:
    storage = _storage()
    engine = _engine(storage)
    for entity_id in ("a", "b", "c", "d"):
        await _put(engine, _entity(entity_id, title=entity_id.upper()))

    page = Query(limit=2, offset=1)
    refs = await engine.query_refs(page)
    assert refs == (
        _ref("arc-a", NOTE_KIND, "b"),
        _ref("arc-a", NOTE_KIND, "c"),
    )
    last = await engine.query_refs(Query(limit=2, offset=2))
    assert last == (
        _ref("arc-a", NOTE_KIND, "c"),
        _ref("arc-a", NOTE_KIND, "d"),
    )
    assert await engine.query_refs(Query(limit=1, offset=10)) == ()
    assert await engine.query_refs(Query()) == (
        _ref("arc-a", NOTE_KIND, "a"),
        _ref("arc-a", NOTE_KIND, "b"),
        _ref("arc-a", NOTE_KIND, "c"),
        _ref("arc-a", NOTE_KIND, "d"),
    )


async def test_query_refs_scoped_and_duplicate_raw_id_across_archives() -> None:
    storage = _storage()
    engine_a = _engine(storage, archive_id="arc-a")
    engine_b = _engine(storage, archive_id="arc-b")
    await _put(engine_a, _entity("same", archive_id="arc-a", title="A"))
    await _put(engine_a, _entity("only-a", archive_id="arc-a", title="Only A"))
    await _put(engine_b, _entity("same", archive_id="arc-b", kind=REF_KIND, title="B"))
    await _put(engine_b, _entity("only-b", archive_id="arc-b", title="B2"))

    refs_a = await engine_a.query_refs(Query())
    refs_b = await engine_b.query_refs(Query())
    assert refs_a == (
        _ref("arc-a", NOTE_KIND, "only-a"),
        _ref("arc-a", NOTE_KIND, "same"),
    )
    assert refs_b == (
        _ref("arc-b", NOTE_KIND, "only-b"),
        _ref("arc-b", REF_KIND, "same"),
    )
    # Query-level archive scope does not leak duplicate raw id from other archive.
    assert await engine_a.query_refs(Query(archive_id="arc-a")) == refs_a
    assert await engine_b.query_refs(Query(archive_id="arc-b")) == refs_b
    # Passing a foreign archive query still uses engine scope (storage explicit scope wins).
    assert await engine_a.query_refs(Query(archive_id="arc-b")) == refs_a


async def test_query_refs_uses_scoped_fetch_many_and_archive_keys() -> None:
    class SpyStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.fetch_calls: list[tuple[tuple[EntityId, ...], str]] = []

        async def fetch_many(
            self,
            ids: Sequence[EntityId],
            archive_id: str = "legacy",
        ) -> tuple[Entity, ...]:
            self.fetch_calls.append((tuple(ids), archive_id))
            return await super().fetch_many(ids, archive_id=archive_id)

    raw = StorageResolver().make_memory_storage()
    storage = SpyStorage(raw)
    engine = _engine(storage, archive_id="arc-a")
    await _put(engine, _entity("a"))
    await _put(engine, _entity("b"))
    refs = await engine.query_refs(Query(limit=1, offset=1))
    assert refs == (_ref("arc-a", NOTE_KIND, "b"),)
    assert storage.fetch_calls == [((EntityId("b"),), "arc-a")]


async def test_query_refs_legacy_fallback_when_keys_empty() -> None:
    class LegacyResultStorage(StorageAdapter):
        async def query(
            self,
            query: Query,
            *,
            archive_id: str | None = None,
        ) -> QueryResult:
            result = await super().query(query, archive_id=archive_id)
            return QueryResult(
                ids=result.ids,
                total=result.total,
                limit=result.limit,
                offset=result.offset,
                archive_id=result.archive_id,
                keys=(),
            )

    storage = LegacyResultStorage(StorageResolver().make_memory_storage())
    engine = _engine(storage, archive_id="arc-legacy")
    await _put(engine, _entity("a", archive_id="arc-legacy"))
    await _put(engine, _entity("b", archive_id="arc-legacy"))
    await _put(engine, _entity("c", archive_id="arc-legacy"))

    refs = await engine.query_refs(Query(limit=2, offset=1))
    assert refs == (
        _ref("arc-legacy", NOTE_KIND, "b"),
        _ref("arc-legacy", NOTE_KIND, "c"),
    )
    assert await engine.query_refs(Query()) == (
        _ref("arc-legacy", NOTE_KIND, "a"),
        _ref("arc-legacy", NOTE_KIND, "b"),
        _ref("arc-legacy", NOTE_KIND, "c"),
    )


async def test_query_refs_skips_missing_foreign_and_invalid_entities() -> None:
    class MixedKeysStorage(StorageAdapter):
        async def query(
            self,
            query: Query,
            *,
            archive_id: str | None = None,
        ) -> QueryResult:
            del query, archive_id
            return QueryResult(
                ids=(
                    EntityId("a"),
                    EntityId("missing"),
                    EntityId("same"),
                    EntityId("ghost"),
                ),
                keys=(
                    ("arc-a", EntityId("a")),
                    ("arc-a", EntityId("missing")),
                    ("arc-b", EntityId("same")),
                    ("arc-a", EntityId("ghost")),
                ),
                total=4,
            )

        async def fetch_many(
            self,
            ids: Sequence[EntityId],
            archive_id: str = "legacy",
        ) -> tuple[Entity, ...]:
            result: list[Entity] = []
            for entity_id in ids:
                if entity_id == EntityId("a"):
                    result.append(_entity("a", archive_id=archive_id))
                elif entity_id == EntityId("ghost"):
                    # Invalid/foreign entity returned for a scoped id: skip.
                    result.append(_entity("ghost", archive_id="arc-other"))
            return tuple(result)

    engine = _engine(MixedKeysStorage(StorageResolver().make_memory_storage()), archive_id="arc-a")
    refs = await engine.query_refs(Query())
    assert refs == (_ref("arc-a", NOTE_KIND, "a"),)

    class SameRawIdForeignKeyStorage(StorageAdapter):
        async def query(
            self,
            query: Query,
            *,
            archive_id: str | None = None,
        ) -> QueryResult:
            del query, archive_id
            return QueryResult(
                ids=(EntityId("same"), EntityId("same")),
                keys=(
                    ("arc-b", EntityId("same")),
                    ("arc-a", EntityId("same")),
                ),
                total=2,
            )

    raw = StorageResolver().make_memory_storage()
    setup_a = _engine(StorageAdapter(raw), archive_id="arc-a")
    setup_b = _engine(StorageAdapter(raw), archive_id="arc-b")
    await _put(setup_a, _entity("same", archive_id="arc-a", title="A"))
    await _put(setup_b, _entity("same", archive_id="arc-b", kind=REF_KIND, title="B"))
    same_engine = _engine(SameRawIdForeignKeyStorage(raw), archive_id="arc-a")
    assert await same_engine.query_refs(Query()) == (_ref("arc-a", NOTE_KIND, "same"),)


async def test_query_refs_excludes_tombstones_and_exports_contract() -> None:
    storage = _storage()
    engine = _engine(storage)
    await _put(engine, _entity("keep"))
    await _put(engine, _entity("gone"))
    assert await engine.delete(EntityId("gone"), WRITER) == []
    assert await engine.query_refs(Query()) == (_ref("arc-a", NOTE_KIND, "keep"),)

    from hellen_agora.psi.contracts.beta import ArchiveEngine as ContractArchiveEngine

    assert ContractArchiveEngine.query_refs is ArchiveEngine.query_refs
    assert ContractArchiveEngine.query_objects is ArchiveEngine.query_objects
    assert callable(ContractArchiveEngine.query_refs)
    assert callable(ContractArchiveEngine.query_objects)
    assert ArchiveEngine.query_objects is ArchiveEngine.query_refs
