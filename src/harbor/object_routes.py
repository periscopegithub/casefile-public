from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import TypeAdapter
from sqlalchemy import func, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import (
    approval,
    entity_compare,
    object_comparison,
    object_sets,
    source_policy,
    type_store,
    type_violations,
)
from harbor.auth import Identity, Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.entity_detail_contracts import CompareMany, CompareManyRequest, Timeline
from harbor.object_comparison_contracts import ComparisonRequest, ObjectComparison
from harbor.object_set_contracts import (
    AroundSet,
    BaseSet,
    CombinedSet,
    ObjectQuery,
    ObjectQueryPage,
    ObjectSet,
    QueryField,
    QueryFields,
    QueryLinkType,
    QueryObjectType,
    SavedObjectSet,
    SavedSetRun,
    SaveObjectSet,
    validate_object_set,
)
from harbor.object_set_rows import SavedObjectSetRow
from harbor.ontology import OntologyError, check_properties, validate_snapshot
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectDetail,
    ObjectPage,
    ObjectRecord,
    OntologySnapshot,
    PropertyDecision,
    RecordVersion,
    ValidationResult,
)
from harbor.ontology_rows import ObjectRow, RecordVersionRow
from harbor.ontology_writes import value_types
from harbor.property_actions import property_decisions
from harbor.schemas import Workspace
from harbor.source_policy import (
    Visibility,
    shown_versions,
    source_labels,
    viewer_snapshot,
    visible_evidence_ids,
    with_evidence,
)
from harbor.store import load_workspace
from harbor.viewer_workspace import lineage, shown_proposal

SETS: TypeAdapter[Any] = TypeAdapter(ObjectSet)
MAX_SAVED_SETS = 20
MAX_TYPE_ID = 80


def saved_contract(row: SavedObjectSetRow, maps: object_sets.TypeMaps) -> SavedObjectSet:
    node = SETS.validate_python(row.payload)
    try:
        validate_object_set(node, maps.object_types, maps.link_types)
    except object_sets.DefinitionError as error:
        reason = f"{error.path}: {error.message}"
        return SavedObjectSet(
            id=row.id, name=row.name, version=row.version, set=node, stale=True, stale_reason=reason
        )
    return SavedObjectSet(id=row.id, name=row.name, version=row.version, set=node)


def linked_ids(node: object_sets.Node) -> set[str]:
    match node:
        case BaseSet():
            return {item.object_id for item in node.linked_to}
        case AroundSet():
            return linked_ids(node.of)
        case CombinedSet():
            return set().union(*(linked_ids(item) for item in node.sets))


def without_unseen(node: object_sets.Node, shown: set[str]) -> object_sets.Node:
    match node:
        case BaseSet():
            kept = [item for item in node.linked_to if item.object_id in shown]
            return node.model_copy(update={"linked_to": kept})
        case AroundSet():
            return node.model_copy(update={"of": without_unseen(node.of, shown)})
        case CombinedSet():
            return node.model_copy(update={"sets": [without_unseen(n, shown) for n in node.sets]})


async def readable_saved(
    session: AsyncSession,
    visibility: Visibility,
    row: SavedObjectSetRow,
    maps: object_sets.TypeMaps,
) -> SavedObjectSet:
    """The saved set without the linked objects the owner can't see (D-61); display only."""
    saved = saved_contract(row, maps)
    named = linked_ids(saved.set)
    if not named:
        return saved
    statement = select(ObjectRow.id).where(ObjectRow.id.in_(named))
    shown = set(await session.scalars(visibility.objects(statement, ObjectRow)))
    return saved.model_copy(update={"set": without_unseen(saved.set, shown)})


async def readable_decisions(
    session: AsyncSession,
    visibility: Visibility,
    user: Member,
    workspace: Workspace,
    object_id: str,
) -> list[PropertyDecision]:
    """The object's value selections as every proposal listing shows them (D11, D-37, D-38)."""
    if visibility.readable is None:
        return property_decisions(workspace, object_id)
    seen = await lineage(session, visibility, user)
    shown = [shown_proposal(p, seen) for p in workspace.proposals if p.target_id == object_id]
    listed = workspace.model_copy(update={"proposals": [p for p in shown if p is not None]})
    return property_decisions(listed, object_id)


def named_sources(detail: object_sets.Neighbourhood, decisions: list[PropertyDecision]) -> set[str]:
    """Every data source the response names, so each one gets its label."""
    record = detail.object
    named = {
        record.name_source_id,
        record.description_source_id,
        *record.property_sources.values(),
    }
    named |= {assertion.data_source_id for assertion in detail.assertions}
    named |= {link.data_source_id for link in detail.links}
    for decision in decisions:
        change = decision.change
        named |= {
            change.assertion.data_source_id,
            change.object_name_source_id,
            change.previous_source_id,
            change.object_description_source_id,
        }
    return named - {""}


def create_object_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("/ontology")
    async def ontology(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> OntologySnapshot:
        visibility = await source_policy.visibility_for(session, user)
        return await viewer_snapshot(session, visibility)

    @router.get("/objects/{object_id}/history")
    async def history(
        object_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[RecordVersion]:
        visibility = await source_policy.visibility_for(session, user)
        current = await session.get(ObjectRow, object_id)
        if current is not None and not await object_sets.get_object(session, visibility, object_id):
            raise HTTPException(404, "Object not found")
        payload = RecordVersionRow.payload
        related = (
            select(RecordVersionRow.kind, RecordVersionRow.record_id)
            .where(
                or_(
                    (RecordVersionRow.kind == "assertion")
                    & (payload["object_id"].astext == object_id),
                    (RecordVersionRow.kind == "link")
                    & or_(
                        payload["source_id"].astext == object_id,
                        payload["target_id"].astext == object_id,
                    ),
                ),
            )
            .distinct()
        )
        rows = list(
            await session.scalars(
                select(RecordVersionRow)
                .where(
                    or_(
                        (RecordVersionRow.kind == "object")
                        & (RecordVersionRow.record_id == object_id),
                        tuple_(RecordVersionRow.kind, RecordVersionRow.record_id).in_(related),
                    ),
                )
                .order_by(RecordVersionRow.id.desc())
            )
        )
        # A deleted object answers while the reader reads its last version's name (D-10).
        if current is None:
            if not any(r.kind == "object" for r in rows):
                raise HTTPException(404, "Object not found")
            readable = visibility.readable
            if readable is not None and await source_policy.hidden_history(
                session, readable, ids=[object_id]
            ):
                raise HTTPException(404, "Object not found")
        return [
            RecordVersion.model_validate(
                {
                    "kind": shown.row.kind,
                    "record_id": shown.row.record_id,
                    "version": shown.row.version,
                    "operation": shown.row.operation,
                    "payload": shown.payload,
                    "actor": shown.row.actor,
                    "cause_kind": shown.row.cause_kind,
                    "cause_id": shown.row.cause_id,
                    "recorded_at": shown.row.recorded_at.isoformat(),
                }
            )
            for shown in await shown_versions(session, visibility, rows)
        ]

    async def run_query(
        session: AsyncSession,
        user: Identity,
        request: ObjectQuery,
        *,
        offset: int | None = None,
        validate: bool = True,
        counted: bool = True,
    ) -> ObjectQueryPage:
        visibility = await source_policy.visibility_for(session, user)
        try:
            return await object_sets.query(
                session,
                visibility,
                request,
                offset=offset,
                validate=validate,
                counted=counted,
            )
        except object_sets.DefinitionError as error:
            raise HTTPException(422, {"path": error.path, "message": error.message}) from None
        except (
            object_sets.InvalidCursor,
            object_sets.ObjectQueryDataError,
            source_policy.UnknownProperty,
        ) as error:
            raise HTTPException(422, str(error)) from None
        except object_sets.ObjectQueryTimeout as error:
            raise HTTPException(503, str(error)) from None

    @router.get("/objects")
    async def objects(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        kind: str = "",
        q: Annotated[str, Query(max_length=200)] = "",
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> ObjectPage:
        if len(kind) > MAX_TYPE_ID:
            return ObjectPage(items=[], total=0, offset=offset, limit=limit)
        listing = ObjectQuery(
            set=BaseSet(kind="base", types=[kind] if kind else [], q=q), limit=limit
        )
        page = await run_query(session, user, listing, offset=offset, validate=False, counted=False)
        return ObjectPage(items=page.items, total=page.total, offset=offset, limit=limit)

    @router.post("/object-sets/query")
    async def query_objects(
        request: ObjectQuery,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ObjectQueryPage:
        return await run_query(session, user, request)

    @router.post("/objects/compare")
    async def compare_objects(
        request: ComparisonRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ObjectComparison:
        visibility = await source_policy.visibility_for(session, user)
        try:
            return await object_comparison.compare_objects(session, visibility, request)
        except object_comparison.ObjectNotFound:
            raise HTTPException(404, "Object not found") from None
        except object_sets.ObjectQueryTimeout:
            raise HTTPException(504, "Comparison took too long") from None

    @router.post("/objects/compare-many")
    async def compare_many(
        request: CompareManyRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> CompareMany:
        try:
            entity_compare.check_count(request.object_ids)
        except entity_compare.CompareCount as error:
            raise HTTPException(422, str(error)) from None
        visibility = await source_policy.visibility_for(session, user)
        try:
            return await entity_compare.compare_many(session, visibility, request)
        except object_comparison.ObjectNotFound:
            raise HTTPException(404, "Object not found") from None
        except object_sets.ObjectQueryTimeout:
            raise HTTPException(504, "Comparison took too long") from None

    @router.get("/objects/{object_id}/timeline")
    async def timeline(
        object_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Timeline:
        visibility = await source_policy.visibility_for(session, user)
        found = await entity_compare.timeline(session, visibility, object_id)
        if found is None:
            raise HTTPException(404, "Object not found")
        return found

    @router.get("/object-sets/fields")
    async def query_fields(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> QueryFields:
        maps = await object_sets.type_maps(session)
        states = await type_store.statuses(session)
        return QueryFields(
            object_types=[
                QueryObjectType(
                    id=t.id,
                    label=t.label,
                    properties=[
                        QueryField(name=p.name, label=p.label, kind=p.kind, deprecated=p.deprecated)
                        for p in t.properties
                    ],
                    status=states.get(("object", t.id), "active"),
                )
                for t in maps.latest_object_types.values()
            ],
            link_types=[
                QueryLinkType(
                    id=t.id,
                    label=t.label,
                    directional=t.directional,
                    status=states.get(("link", t.id), "active"),
                    source_label=t.source_label,
                    target_label=t.target_label,
                )
                for t in maps.link_types.values()
            ],
        )

    async def saved_row(session: AsyncSession, user: Identity, set_id: UUID) -> SavedObjectSetRow:
        row = await session.get(SavedObjectSetRow, (user.id, str(set_id)))
        if row is None:
            raise HTTPException(404, "Saved set not found")
        return row

    async def lock_saved_sets(session: AsyncSession, user: Identity) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
            {"scope": f"object-sets:{user.id}"},
        )

    @router.get("/object-sets/saved")
    async def saved_sets(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[SavedObjectSet]:
        maps = await object_sets.type_maps(session)
        visibility = await source_policy.visibility_for(session, user)
        rows = await session.scalars(
            select(SavedObjectSetRow)
            .where(SavedObjectSetRow.user_id == user.id)
            .order_by(SavedObjectSetRow.name, SavedObjectSetRow.id)
        )
        return [await readable_saved(session, visibility, row, maps) for row in rows.all()]

    @router.get("/object-sets/saved/{set_id}")
    async def saved_set(
        set_id: UUID,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> SavedObjectSet:
        row = await saved_row(session, user, set_id)
        visibility = await source_policy.visibility_for(session, user)
        return await readable_saved(session, visibility, row, await object_sets.type_maps(session))

    @router.put("/object-sets/saved/{set_id}")
    async def save_set(
        set_id: UUID,
        candidate: SaveObjectSet,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> SavedObjectSet:
        maps = await object_sets.type_maps(session)
        try:
            validate_object_set(candidate.set, maps.object_types, maps.link_types)
        except object_sets.DefinitionError as error:
            raise HTTPException(422, {"path": error.path, "message": error.message}) from None
        await lock_saved_sets(session, user)
        mine = SavedObjectSetRow.user_id == user.id
        name = candidate.name.strip()
        row = await session.get(SavedObjectSetRow, (user.id, str(set_id)))
        if row is None:
            if candidate.expected_version is not None:
                raise HTTPException(409, "Set no longer exists; save a new set")
            count = await session.scalar(
                select(func.count()).select_from(SavedObjectSetRow).where(mine)
            )
            if (count or 0) >= MAX_SAVED_SETS:
                raise HTTPException(409, f"Maximum {MAX_SAVED_SETS} saved sets per account")
        elif row.version != candidate.expected_version:
            raise HTTPException(409, "Set changed in another session; reload before saving")
        clash = await session.scalar(
            select(SavedObjectSetRow.id).where(
                mine, SavedObjectSetRow.name == name, SavedObjectSetRow.id != str(set_id)
            )
        )
        if clash is not None:
            raise HTTPException(409, "A saved set with this name already exists")
        if row is None:
            row = SavedObjectSetRow(user_id=user.id, id=str(set_id), version=0)
            session.add(row)
        row.name = name
        row.version += 1
        row.payload = SETS.dump_python(candidate.set, mode="json")
        await session.flush()
        visibility = await source_policy.visibility_for(session, user)
        return await readable_saved(session, visibility, row, maps)

    @router.delete("/object-sets/saved/{set_id}")
    async def delete_set(
        set_id: UUID,
        expected_version: int,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> SavedObjectSet:
        await lock_saved_sets(session, user)
        row = await saved_row(session, user, set_id)
        if row.version != expected_version:
            raise HTTPException(409, "Set changed in another session; reload before deleting")
        visibility = await source_policy.visibility_for(session, user)
        result = await readable_saved(
            session, visibility, row, await object_sets.type_maps(session)
        )
        await session.delete(row)
        return result

    @router.post("/object-sets/saved/{set_id}/query")
    async def run_saved_set(
        set_id: UUID,
        run: SavedSetRun,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ObjectQueryPage:
        row = await saved_row(session, user, set_id)
        request = ObjectQuery(
            set=SETS.validate_python(row.payload), limit=run.limit, cursor=run.cursor
        )
        return await run_query(session, user, request)

    @router.get("/objects/{object_id}")
    async def object_detail(
        object_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ObjectDetail:
        visibility = await source_policy.visibility_for(session, user)
        found = await object_sets.object_neighbourhood(session, visibility, object_id)
        if found is None:
            raise HTTPException(404, "Object not found")
        workspace = await load_workspace(session, ontology=False)
        decisions = await readable_decisions(session, visibility, user, workspace, object_id)
        flagged = await type_violations.read(session, visibility, "object", [object_id])
        linked = await type_violations.read(
            session, visibility, "link", [link.id for link in found.links]
        )
        definitions = [found.definition, *found.link_types]
        return ObjectDetail(
            object=found.object,
            definition=found.definition,
            assertions=found.assertions,
            links=found.links,
            link_types=found.link_types,
            property_decisions=decisions,
            violations=flagged.get(object_id, []),
            link_violations=linked,
            type_status=await type_store.status_of(session, "object", found.object.type_id)
            or "active",
            value_types=list((await value_types(session, definitions)).values()),
            source_labels=await source_labels(session, named_sources(found, decisions)),
        )

    @router.post("/objects/validate")
    @router.post("/links/validate")
    async def validate_candidate(
        request: Request,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        candidate: ObjectRecord | LinkRecord,
    ) -> ValidationResult:
        approval.require_proposer(user)
        visibility = await source_policy.visibility_for(session, user)
        visible = await visible_evidence_ids(session, visibility)
        workspace = with_evidence(await load_workspace(session, ontology=False), visible)
        snapshot = await viewer_snapshot(session, visibility)
        if isinstance(candidate, ObjectRecord) and request.url.path.endswith("/objects/validate"):
            snapshot = snapshot.model_copy(
                update={
                    "objects": [
                        *[o for o in snapshot.objects if o.id != candidate.id],
                        candidate,
                    ]
                }
            )
        elif isinstance(candidate, LinkRecord) and request.url.path.endswith("/links/validate"):
            snapshot = snapshot.model_copy(
                update={
                    "links": [
                        *[link for link in snapshot.links if link.id != candidate.id],
                        candidate,
                    ]
                }
            )
        else:
            raise HTTPException(422, "Candidate does not match this endpoint")
        limits = await value_types(session, [*snapshot.object_types, *snapshot.link_types])
        definitions = {
            (t.id, t.version): t.properties for t in [*snapshot.object_types, *snapshot.link_types]
        }
        try:
            validate_snapshot(snapshot, workspace)
            properties = definitions.get((candidate.type_id, candidate.type_version))
            if properties is not None:
                check_properties(properties, candidate.properties, limits)
        except OntologyError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ValidationResult()

    return router
