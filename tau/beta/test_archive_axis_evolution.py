"""tau/beta: additive AxisDefinition evolution in ArchiveEngine.sync_manifests."""

from __future__ import annotations

from datetime import UTC, datetime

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
    MutationMode,
    Provenance,
    StorageSchema,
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
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

PROVENANCE = Provenance(actor=Actor.USER, source="test", at=datetime(2026, 1, 1, tzinfo=UTC))
SCHEMA_POLICY = KindPolicy(
    kind=Kind("hellen.agent.step"),
    mutation=MutationMode.APPEND_ONLY,
    delete=DeleteMode.FORBID,
)
MANIFEST_POLICY = KindPolicy(
    kind=Kind("step"),
    mutation=MutationMode.APPEND_ONLY,
    delete=DeleteMode.FORBID,
)


def _schema_axis(values: tuple[str, ...], **kwargs: object) -> AxisDefinition:
    return AxisDefinition(
        name="hellen.agent.step_kind",
        kind=AxisKind.CATEGORICAL,
        strict=True,
        values=values,
        **kwargs,  # type: ignore[arg-type]
    )


def _manifest_axis(values: tuple[str, ...], **kwargs: object) -> AxisDefinition:
    return AxisDefinition(
        name="step_kind",
        kind=AxisKind.CATEGORICAL,
        strict=True,
        values=values,
        **kwargs,  # type: ignore[arg-type]
    )


def _manifest(
    values: tuple[str, ...],
    *,
    axis_kwargs: dict[str, object] | None = None,
    policy: KindPolicy = MANIFEST_POLICY,
    extra_axis: AxisDefinition | None = None,
) -> ArchiveTypeManifest:
    axis = _manifest_axis(values, **(axis_kwargs or {}))
    axes = (axis,) if extra_axis is None else (axis, extra_axis)
    return ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("step",),
        axes=axes,
        kind_policies=(policy,),
    )


def _engine(
    manifest: ArchiveTypeManifest,
    schema: StorageSchema,
) -> tuple[ArchiveEngine, StorageAdapter]:
    storage = StorageAdapter(StorageResolver().make_memory_storage(schema))
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    return ArchiveEngine(registry, storage), storage


def _step(entity_id: str, step_kind: str) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.agent.step"),
        provenance=PROVENANCE,
        facets={
            "hellen.agent.step_kind": (CategoricalValue(value=step_kind),),
            "hellen.agent.title": (TextValue(value="Step"),),
        },
    )


def _facet_category(entity: Entity, axis: str) -> str:
    value = entity.facets[axis][0]
    assert isinstance(value, CategoricalValue)
    return value.value


async def test_additive_step_kind_values_sync_succeeds_and_keeps_entities_readable() -> None:
    title_axis = AxisDefinition(
        name="hellen.agent.title",
        kind=AxisKind.TEXT,
        sortable=True,
        searchable=True,
    )
    old_schema = StorageSchema(
        version=3,
        axes=(_schema_axis(("tool_call", "assistant")), title_axis),
        kind_policies=(SCHEMA_POLICY,),
    )
    manifest = _manifest(
        ("tool_call", "assistant", "user_input", "future_step"),
        extra_axis=AxisDefinition(
            name="title",
            kind=AxisKind.TEXT,
            sortable=True,
            searchable=True,
        ),
    )
    engine, storage = _engine(manifest, old_schema)
    existing = _step("step-1", "assistant")
    assert await storage.put(existing) == []
    stored_before = await engine.get(EntityId("step-1"))
    assert stored_before is not None
    assert _facet_category(stored_before, "hellen.agent.step_kind") == "assistant"

    changed = await engine.sync_manifests()
    assert changed == ["core.parent", "hellen.agent.step_kind"]
    schema = await storage.get_schema()
    assert schema.version == 4
    updated_axis = schema.axis("hellen.agent.step_kind")
    assert updated_axis is not None
    assert updated_axis.values == (
        "tool_call",
        "assistant",
        "user_input",
        "future_step",
    )
    assert updated_axis.strict is True
    assert schema.policy("hellen.agent.step") == SCHEMA_POLICY
    title_schema_axis = schema.axis("hellen.agent.title")
    assert title_schema_axis is not None
    assert title_schema_axis.sortable is True
    assert title_schema_axis.searchable is True

    # Existing entities remain readable/unchanged under the expanded schema.
    stored_after = await engine.get(EntityId("step-1"))
    assert stored_after == stored_before
    assert await engine.list() == (stored_before,)
    assert await engine.count() == 1

    # New additive value is accepted; append-only kind policy still applies.
    writer = CommandContext(
        actor=ArchiveActor.AGENT,
        scopes=frozenset({ArchiveScope.APPEND, ArchiveScope.WRITE}),
    )
    new_step = _step("step-2", "user_input")
    assert await engine.append(new_step, writer) == []
    stored_new = await engine.get(EntityId("step-2"))
    assert stored_new is not None
    assert _facet_category(stored_new, "hellen.agent.step_kind") == "user_input"

    # Second forced sync is a no-op: no changed list and no schema bump.
    assert await engine.sync_manifests(force=True) == []
    assert (await storage.get_schema()).version == 4


async def test_additive_sync_bumps_schema_version_and_changed_list() -> None:
    old_schema = StorageSchema(
        version=7,
        axes=(_schema_axis(("tool_call",)),),
        kind_policies=(SCHEMA_POLICY,),
    )
    manifest = _manifest(
        ("tool_call", "user_input"),
        extra_axis=AxisDefinition(
            name="title",
            kind=AxisKind.TEXT,
            sortable=True,
            searchable=True,
        ),
    )
    engine, storage = _engine(manifest, old_schema)

    changed = await engine.sync_manifests()
    assert changed == ["core.parent", "hellen.agent.step_kind", "hellen.agent.title"]
    schema = await storage.get_schema()
    assert schema.version == 8
    assert schema.axis("hellen.agent.title") is not None
    axis = schema.axis("hellen.agent.step_kind")
    assert axis is not None
    assert axis.values == ("tool_call", "user_input")


async def test_incompatible_axis_values_and_fields_conflict() -> None:
    old_axis = _schema_axis(("tool_call", "assistant"))
    old_schema = StorageSchema(
        version=3,
        axes=(old_axis,),
        kind_policies=(SCHEMA_POLICY,),
    )

    # Removing an existing vocabulary value is not additive evolution.
    removed_engine, removed_storage = _engine(
        _manifest(("tool_call", "user_input")),
        old_schema,
    )
    with pytest.raises(ArchiveValidationError, match="conflicts with existing storage schema"):
        await removed_engine.sync_manifests()
    assert (await removed_storage.get_schema()) == old_schema

    # Changing kind/strict/multi/required/sortable/searchable/description/etc.
    incompatible_manifests = [
        ArchiveTypeManifest(
            namespace="hellen",
            type_id="agent",
            first_party=True,
            object_kinds=("step",),
            axes=(
                AxisDefinition(
                    name="step_kind",
                    kind=AxisKind.TEXT,
                ),
            ),
            kind_policies=(MANIFEST_POLICY,),
        ),
        ArchiveTypeManifest(
            namespace="hellen",
            type_id="agent",
            first_party=True,
            object_kinds=("step",),
            axes=(
                AxisDefinition(
                    name="step_kind",
                    kind=AxisKind.CATEGORICAL,
                    strict=False,
                    values=("tool_call", "assistant", "user_input"),
                ),
            ),
            kind_policies=(MANIFEST_POLICY,),
        ),
    ]
    incompatible_axis_kwargs: list[dict[str, object]] = [
        {"multi": True},
        {"required": True},
        {"display": False},
        {"searchable": True},
        {"description": "changed"},
    ]
    for axis_kwargs in incompatible_axis_kwargs:
        incompatible_manifests.append(
            _manifest(("tool_call", "assistant", "user_input"), axis_kwargs=axis_kwargs)
        )
    for manifest in incompatible_manifests:
        engine, storage = _engine(manifest, old_schema)
        with pytest.raises(
            ArchiveValidationError,
            match="conflicts with existing storage schema",
        ):
            await engine.sync_manifests()
        assert (await storage.get_schema()) == old_schema


async def test_kind_policy_conflict_is_unchanged() -> None:
    old_schema = StorageSchema(
        version=3,
        axes=(_schema_axis(("tool_call", "assistant")),),
        kind_policies=(SCHEMA_POLICY,),
    )
    conflicting_policy = KindPolicy(
        kind=Kind("step"),
        mutation=MutationMode.IMMUTABLE,
        delete=DeleteMode.TOMBSTONE,
    )
    engine, storage = _engine(
        _manifest(
            ("tool_call", "assistant", "user_input"),
            policy=conflicting_policy,
        ),
        old_schema,
    )
    with pytest.raises(ArchiveValidationError, match="kind policy .* conflicts"):
        await engine.sync_manifests()
    assert (await storage.get_schema()) == old_schema
