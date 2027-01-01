"""tau/beta: template-defined dynamic kinds (Phase 0 first slice)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    DeleteMode,
    Entity,
    EntityId,
    Kind,
    KindPolicy,
    MeasurableValue,
    MutationMode,
    Provenance,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
    DynamicKindSpec,
)
from hellen_agora.psi.contracts.beta import (
    ARCHIVE_TYPE_ENTRY_GROUP,
    ArchiveEngine,
    ArchiveTypeRegistry,
    UnknownArchiveTypeError,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
WRITER = CommandContext(
    actor=ArchiveActor.AGENT,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND}),
)

NOTES_MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="notes",
    first_party=True,
    dynamic_kinds=True,
    object_kinds=("note",),
    axes=(AxisDefinition(name="title", kind=AxisKind.TEXT, searchable=True),),
    kind_policies=(
        KindPolicy(
            kind=Kind("note"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
    ),
)
STATIC_NOTES_MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="notes",
    first_party=True,
    dynamic_kinds=False,
    object_kinds=("note",),
)


def character_spec() -> DynamicKindSpec:
    return DynamicKindSpec(
        kind="character",
        version="1",
        template_id="character-template",
        axes=(
            AxisDefinition(name="name", kind=AxisKind.TEXT, searchable=True),
            AxisDefinition(
                name="role",
                kind=AxisKind.CATEGORICAL,
                strict=True,
                values=("hero", "villain"),
            ),
        ),
        kind_policies=(KindPolicy(kind=Kind("character"), mutation=MutationMode.MUTABLE),),
    )


def planet_spec() -> DynamicKindSpec:
    return DynamicKindSpec(
        kind="planet",
        axes=(
            AxisDefinition(name="name", kind=AxisKind.TEXT),
            AxisDefinition(name="moons", kind=AxisKind.MEASURABLE),
        ),
        kind_policies=(
            KindPolicy(
                kind=Kind("planet"),
                mutation=MutationMode.APPEND_ONLY,
                delete=DeleteMode.FORBID,
            ),
        ),
    )


def make_engine(
    manifest: ArchiveTypeManifest = NOTES_MANIFEST,
    *,
    register: bool = True,
) -> tuple[ArchiveEngine, ArchiveTypeRegistry, StorageAdapter]:
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    if register and manifest.dynamic_kinds:
        registry.register_dynamic_kind(manifest.canonical_type, character_spec())
        registry.register_dynamic_kind(manifest.canonical_type, planet_spec())
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    return ArchiveEngine(registry, storage), registry, storage


def character_entity(entity_id: str = "char-1") -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.notes.character"),
        provenance=PROVENANCE,
        facets={
            "hellen.notes.character.name": (TextValue(value="Alice"),),
            "hellen.notes.character.role": (CategoricalValue(value="hero"),),
        },
    )


def planet_entity(entity_id: str = "planet-1") -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.notes.planet"),
        provenance=PROVENANCE,
        facets={
            "hellen.notes.planet.name": (TextValue(value="Mars"),),
            "hellen.notes.planet.moons": (MeasurableValue(value=2, unit="count"),),
        },
    )


def test_registry_dynamic_kind_registration_resolution_and_export() -> None:
    assert (
        DynamicKindSpec
        is __import__("hellen_agora.alpha.public", fromlist=["DynamicKindSpec"]).DynamicKindSpec
    )
    registry = ArchiveTypeRegistry([], builtins=[NOTES_MANIFEST])
    assert registry.available == (NOTES_MANIFEST,)

    char_kind = registry.register_dynamic_kind("hellen.notes", character_spec())
    planet_kind = registry.register_dynamic_kind("hellen.notes", planet_spec())
    assert char_kind == "hellen.notes.character"
    assert planet_kind == "hellen.notes.planet"
    # Tool gating sees base archive type only.
    assert registry.available == (NOTES_MANIFEST,)
    assert registry.get("hellen.notes") is NOTES_MANIFEST
    assert [spec.kind for spec in registry.dynamic_specs()] == ["character", "planet"]
    assert [spec.kind for spec in registry.dynamic_specs("hellen.notes")] == [
        "character",
        "planet",
    ]

    resolved = registry.resolve_dynamic_kind(char_kind)
    assert resolved is not None
    manifest, spec = resolved
    assert manifest.canonical_type == "hellen.notes"
    assert spec == character_spec()
    assert registry.effective_manifest(char_kind) is NOTES_MANIFEST
    assert [axis.name for axis in registry.effective_axes(char_kind)] == [
        "hellen.notes.character.name",
        "hellen.notes.character.role",
    ]
    assert [axis.name for axis in registry.effective_axes(planet_kind)] == [
        "hellen.notes.planet.name",
        "hellen.notes.planet.moons",
    ]
    assert [str(policy.kind) for policy in registry.effective_kind_policies(char_kind)] == [
        "hellen.notes.character"
    ]
    assert [str(policy.kind) for policy in registry.effective_kind_policies(planet_kind)] == [
        "hellen.notes.planet"
    ]
    assert registry.dynamic_kind_spec(char_kind) == character_spec()
    assert registry.resolve_dynamic_kind("hellen.notes.missing") is None
    with pytest.raises(UnknownArchiveTypeError):
        registry.effective_axes("hellen.notes.missing")

    # Disabled base type hides dynamic resolution, enable restores it.
    registry.disable("hellen.notes")
    assert registry.resolve_dynamic_kind(char_kind) is None
    with pytest.raises(UnknownArchiveTypeError):
        registry.register_dynamic_kind("hellen.notes", DynamicKindSpec(kind="location"))
    registry.enable("hellen.notes")
    assert registry.resolve_dynamic_kind(char_kind) is not None


def test_dynamic_kind_disabled_by_default_and_conflicts_fail_closed() -> None:
    registry = ArchiveTypeRegistry([], builtins=[STATIC_NOTES_MANIFEST])
    with pytest.raises(ArchiveValidationError):
        registry.register_dynamic_kind("hellen.notes", character_spec())
    with pytest.raises(UnknownArchiveTypeError):
        registry.register_dynamic_kind("hellen.missing", character_spec())

    registry = ArchiveTypeRegistry([], builtins=[NOTES_MANIFEST])
    registry.register_dynamic_kind("hellen.notes", character_spec())
    with pytest.raises(ArchiveValidationError):
        registry.register_dynamic_kind("hellen.notes", character_spec())  # duplicate
    with pytest.raises(ArchiveValidationError):
        registry.register_dynamic_kind(
            "hellen.notes",
            DynamicKindSpec(kind="note"),  # conflicts with static object kind
        )
    # canonical dynamic kind == canonical type of another manifest
    other = ArchiveTypeManifest(namespace="hellen.notes", type_id="character", first_party=True)
    registry2 = ArchiveTypeRegistry([], builtins=[NOTES_MANIFEST, other])
    with pytest.raises(ArchiveValidationError):
        registry2.register_dynamic_kind("hellen.notes", character_spec())
    with pytest.raises(TypeError):
        registry.register_dynamic_kind("hellen.notes", object())  # type: ignore[arg-type]


def test_manifest_mapping_dynamic_kinds_and_validation() -> None:
    class Point:
        name = "notes"
        group = ARCHIVE_TYPE_ENTRY_GROUP

        def load(self) -> dict[str, Any]:
            return {
                "namespace": "hellen",
                "type_id": "notes",
                "first_party": True,
                "dynamic_kinds": True,
            }

    registry = ArchiveTypeRegistry([Point()])
    assert registry.get("hellen.notes").dynamic_kinds is True

    class BadPoint:
        name = "bad"
        group = ARCHIVE_TYPE_ENTRY_GROUP

        def load(self) -> dict[str, Any]:
            return {
                "namespace": "hellen",
                "type_id": "notes",
                "first_party": True,
                "dynamic_kinds": "yes",
            }

    state_rejected = ArchiveTypeRegistry([BadPoint()]).rejected
    assert state_rejected and "dynamic_kinds" in state_rejected[0].reason

    bad_flag: Any = "yes"
    with pytest.raises(ValueError):
        ArchiveTypeManifest(
            namespace="hellen", type_id="notes", first_party=True, dynamic_kinds=bad_flag
        )


async def test_engine_manifest_resolution_sync_put_get() -> None:
    engine, registry, storage = make_engine()
    assert engine._manifest_for_kind(Kind("hellen.notes.character")) is NOTES_MANIFEST
    assert engine._manifest_for_kind(Kind("hellen.notes.planet")) is NOTES_MANIFEST
    with pytest.raises(ArchiveValidationError):
        engine._manifest_for_kind(Kind("hellen.notes.unknown"))

    changed = await engine.sync_manifests()
    assert "core.parent" in changed
    assert "hellen.notes.character.name" in changed
    assert "hellen.notes.character.role" in changed
    assert "hellen.notes.planet.name" in changed
    assert "hellen.notes.planet.moons" in changed
    assert "hellen.notes.character" in changed
    assert "hellen.notes.planet" in changed
    schema = await storage.get_schema()
    assert schema.axis("hellen.notes.character.name") is not None
    assert schema.axis("hellen.notes.character.role") is not None
    assert schema.axis("hellen.notes.planet.name") is not None
    assert schema.axis("hellen.notes.planet.moons") is not None
    char_policy = schema.policy("hellen.notes.character")
    assert char_policy is not None
    assert char_policy.mutation is MutationMode.MUTABLE
    planet_policy = schema.policy("hellen.notes.planet")
    assert planet_policy is not None
    assert planet_policy.delete is DeleteMode.FORBID
    # base type schema still present
    assert schema.axis("hellen.notes.title") is not None
    assert schema.policy("hellen.notes.note") is not None

    entity = character_entity()
    assert await engine.put(entity, WRITER) == []
    stored = await engine.get(EntityId("char-1"))
    assert stored is not None
    assert stored.id == entity.id
    assert stored.kind == entity.kind
    assert stored.facets == entity.facets
    # planet append-only dynamic policy + dynamic axes works too.
    assert await engine.append(planet_entity(), WRITER) == []
    stored_planet = await engine.get(EntityId("planet-1"))
    assert stored_planet is not None
    assert stored_planet.facets == planet_entity().facets

    # second sync is a no-op; force also no-op.
    assert await engine.sync_manifests(force=True) == []
    assert (await storage.get_schema()).version == schema.version


async def test_engine_dynamic_kind_axes_namespace_validation() -> None:
    engine, _registry, storage = make_engine()
    await engine.sync_manifests()
    schema_before = await storage.get_schema()

    bad_axes = [
        "hellen.notes.title",  # base manifest axis, not dynamic kind namespace
        "hellen.notes.planet.name",  # other dynamic kind namespace
        "hellen.notes.character.unknown",  # undeclared dynamic axis
        "acme.other.axis",  # foreign namespace
    ]
    for index, axis in enumerate(bad_axes):
        entity = Entity(
            id=EntityId(f"bad-{index}"),
            kind=Kind("hellen.notes.character"),
            provenance=PROVENANCE,
            facets={axis: (TextValue(value="x"),)},
        )
        with pytest.raises(ArchiveValidationError):
            await engine.put(entity, WRITER)
        with pytest.raises(ArchiveValidationError):
            engine._validate_entity(entity)
    assert await storage.count() == 0

    # Static base kind remains valid, but cannot use dynamic kind axes.
    static_entity = Entity(
        id=EntityId("note-1"),
        kind=Kind("hellen.notes.note"),
        provenance=PROVENANCE,
        facets={"hellen.notes.title": (TextValue(value="Note"),)},
    )
    assert await engine.put(static_entity, WRITER) == []
    static_bad = Entity(
        id=EntityId("note-bad"),
        kind=Kind("hellen.notes.note"),
        provenance=PROVENANCE,
        facets={"hellen.notes.character.name": (TextValue(value="x"),)},
    )
    with pytest.raises(ArchiveValidationError):
        await engine.put(static_bad, WRITER)

    # Unknown kind is rejected.
    unknown = Entity(
        id=EntityId("unknown-1"),
        kind=Kind("hellen.notes.unknown"),
        provenance=PROVENANCE,
    )
    with pytest.raises(ArchiveValidationError):
        await engine.put(unknown, WRITER)
    assert await storage.get_schema() == schema_before


async def test_engine_registered_after_sync_triggers_next_sync() -> None:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="notes",
        first_party=True,
        dynamic_kinds=True,
        object_kinds=("note",),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine = ArchiveEngine(registry, storage)
    first = await engine.sync_manifests()
    assert "core.parent" in first
    assert registry.dynamic_revision == 0

    registry.register_dynamic_kind("hellen.notes", character_spec())
    assert registry.dynamic_revision == 1
    second = await engine.sync_manifests()
    assert "hellen.notes.character.name" in second
    assert "hellen.notes.character" in second
    assert await engine.put(character_entity(), WRITER) == []
    assert engine._validate_entity(character_entity("char-2")) is manifest


async def test_no_dynamic_kind_when_flag_false_in_engine() -> None:
    engine, registry, storage = make_engine(STATIC_NOTES_MANIFEST, register=False)
    with pytest.raises(ArchiveValidationError):
        registry.register_dynamic_kind("hellen.notes", character_spec())
    entity = character_entity()
    with pytest.raises(ArchiveValidationError):
        await engine.put(entity, WRITER)
    schema = await storage.get_schema()
    assert schema.axis("hellen.notes.character.name") is None
    assert all(str(policy.kind) != "hellen.notes.character" for policy in schema.kind_policies)
