from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import action_store, stamping, type_store
from harbor.action_contracts import (
    ActionTypeDefinition,
    BuiltinEdit,
    CreateLinkEdit,
    CreateObjectEdit,
    CreateTaskEdit,
    Parameter,
    RetireLinkEdit,
    changes_graph,
)
from harbor.action_registry import BUILTINS
from harbor.database import now
from harbor.ontology import OntologyError, validate_link, validate_object, validate_source
from harbor.ontology_contracts import (
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    ProposedChanges,
    SourceReference,
    TypeKind,
)
from harbor.ontology_rows import LinkRow
from harbor.ontology_store import load_ontology_slice
from harbor.ontology_writes import (
    Cause,
    StaleRecordError,
    add_links,
    create_objects,
    delete_records,
)
from harbor.requests import ProposalRequest
from harbor.schemas import Workspace
from harbor.source_policy import Visibility
from harbor.type_migration import persist_type_change
from harbor.type_proposals import prepare_type_change

SOURCE_DATE_FUTURE: Final = "The source date can't be in the future"

LEGACY = frozenset(
    {"create_task", "complete_task", "merge_entities", "unmerge_entities", "select_property_value"}
)


@dataclass(frozen=True)
class Prepared:
    workspace: Workspace
    request: ProposalRequest
    definition: ActionTypeDefinition
    changes: ProposedChanges | None
    citation: SourceReference | None


def latest_today() -> date:
    """Today in UTC+14, the earliest time zone: no proposer's local today is later (D-11)."""
    return (now() + timedelta(hours=14)).date()


def refuse(message: str) -> HTTPException:
    return HTTPException(422, message)


def loaded(workspace: Workspace) -> OntologySnapshot:
    if workspace.ontology is None:
        raise HTTPException(409, "Ontology is unavailable")
    return workspace.ontology


def normalise(request: ProposalRequest) -> ProposalRequest:
    """Give a built-in request one stored shape, whether it named target_id or parameters."""
    builtin = BUILTINS.get(request.action)
    if builtin is None or request.action not in LEGACY:
        return request
    known = {p.name for p in builtin.parameters}
    if not set(request.parameters) <= known:
        raise refuse(f"Unknown parameters: {sorted(set(request.parameters) - known)}")
    target = request.parameters.get("target") or request.target_id
    other = request.parameters.get("other") or request.other_id
    values = {"target": target, "other": other}
    return request.model_copy(
        update={
            "target_id": target,
            "other_id": other,
            "parameters": {name: values[name] for name in sorted(known)},
        }
    )


async def prepare(
    session: AsyncSession,
    workspace: Workspace,
    request: ProposalRequest,
    *,
    visibility: Visibility,
) -> Prepared:
    definition = await action_store.resolve(session, request.action, request.action_version)
    request = normalise(request)
    if (request.type_change is not None) != (definition.id == "change_type"):
        raise refuse("Only Change a type carries a type change")
    if request.type_change is not None:
        change = await prepare_type_change(session, request.type_change)
        return Prepared(workspace, request, definition, ProposedChanges(type_change=change), None)
    parameters = dict(request.parameters)
    known = {p.name for p in definition.parameters}
    if not set(parameters) <= known:
        raise refuse(f"Unknown parameters: {sorted(set(parameters) - known)}")
    object_ids = [request.target_id, request.other_id] + [
        parameters.get(p.name, "") for p in definition.parameters if p.kind == "object"
    ]
    link_ids = [parameters.get(p.name, "") for p in definition.parameters if p.kind == "link"]
    sliced = await load_ontology_slice(session, workspace, object_ids, link_ids, visibility)
    object_types, link_types = await action_store.current_types(session)
    for parameter in definition.parameters:
        check_parameter(
            parameter, parameters.get(parameter.name, ""), sliced, object_types, link_types
        )
    if len(request.evidence_ids) < definition.evidence.min_sources:
        raise refuse(f"Cite at least {definition.evidence.min_sources} source(s)")
    evidence = {item.id: item for item in workspace.evidence}
    citation = None
    proof = changes_graph(definition)
    if definition.evidence.quote_required or request.quote or (proof and request.evidence_ids):
        if not request.quote or not request.evidence_ids:
            raise refuse("Quote the cited source")
        if proof and len(request.evidence_ids) > 1:
            raise refuse("Cite only one source")
        source = evidence.get(request.evidence_ids[0])
        if source is None:
            raise refuse("Evidence reference not found")
        citation = SourceReference(
            evidence_id=source.id,
            version=source.version,
            sha256=source.sha256,
            locator=source.locator,
            quote=request.quote,
        )
        try:
            validate_source(citation, evidence)
        except OntologyError as exc:
            raise refuse("The quote must appear in the first cited source") from exc
    changes = None
    if definition.id not in LEGACY:
        changes = build_changes(
            definition, parameters, request, sliced, object_types, link_types, citation
        )
        check_changes(changes, sliced, object_types, link_types)
        deprecated = await action_store.deprecated_types(session)
        if any(r.type_id in deprecated for r in [*changes.objects, *changes.links]):
            raise refuse("This type is deprecated")
    return Prepared(
        sliced, request.model_copy(update={"parameters": parameters}), definition, changes, citation
    )


def check_parameter(
    parameter: Parameter,
    value: str,
    sliced: Workspace,
    object_types: dict[str, ObjectType],
    link_types: dict[str, LinkType],
) -> None:
    if not value:
        if parameter.required:
            raise refuse(f"{parameter.label} is required")
        return
    if len(value) > parameter.max_length:
        raise refuse(f"{parameter.label} is too long")
    ontology = loaded(sliced)
    match parameter.kind:
        case "object":
            obj = next((o for o in ontology.objects if o.id == value), None)
            if obj is None:
                raise refuse(f"{parameter.label} is not a known object")
            if parameter.object_types and obj.type_id not in parameter.object_types:
                raise refuse(f"{parameter.label} must be one of {parameter.object_types}")
        case "link":
            link = next((item for item in ontology.links if item.id == value), None)
            if link is None:
                raise refuse(f"{parameter.label} is not a known link")
            if parameter.link_types and link.type_id not in parameter.link_types:
                raise refuse(f"{parameter.label} must be one of {parameter.link_types}")
        case "task":
            if not any(t.id == value and t.status == "open" for t in sliced.tasks):
                raise refuse(f"{parameter.label} is not an open task")
        case "object_type":
            if value not in object_types or (
                parameter.object_types and value not in parameter.object_types
            ):
                raise refuse(f"{parameter.label} is not an allowed object type")
        case "link_type":
            if value not in link_types or (
                parameter.link_types and value not in parameter.link_types
            ):
                raise refuse(f"{parameter.label} is not an allowed relationship")
        case "text":
            pass


def build_changes(
    definition: ActionTypeDefinition,
    parameters: dict[str, str],
    request: ProposalRequest,
    sliced: Workspace,
    object_types: dict[str, ObjectType],
    link_types: dict[str, LinkType],
    citation: SourceReference | None,
) -> ProposedChanges:
    def value(raw: str) -> str:
        return parameters.get(raw[1:], "") if raw.startswith("$") else raw

    ontology = loaded(sliced)
    created: dict[int, ObjectRecord] = {}
    links: list[LinkRecord] = []
    retire: list[LinkRecord] = []
    tasks: list[str] = []
    for index, edit in enumerate(definition.edits):
        match edit:
            case CreateObjectEdit():
                definition_type = object_types[value(edit.type)]
                created[index] = ObjectRecord(
                    id=str(uuid4()),
                    type_id=definition_type.id,
                    type_version=definition_type.version,
                    name=value(edit.name),
                    properties={
                        name: value(raw) for name, raw in edit.properties.items() if value(raw)
                    },
                    source=citation,
                )
            case CreateLinkEdit():
                link_type = link_types[value(edit.type)]

                def endpoint(raw: str) -> str:
                    return created[int(raw[1:])].id if raw.startswith("@") else value(raw)

                links.append(
                    LinkRecord(
                        id=str(uuid4()),
                        type_id=link_type.id,
                        type_version=link_type.version,
                        source_id=endpoint(edit.source),
                        target_id=endpoint(edit.target),
                        evidence_ids=request.evidence_ids,
                        source=citation,
                        metadata={"action": definition.id, "action_version": definition.version},
                    )
                )
            case RetireLinkEdit():
                link_id = value(edit.link)
                retire.extend(link for link in ontology.links if link.id == link_id)
            case CreateTaskEdit():
                tasks.append(value(edit.title) or request.title)
            case BuiltinEdit():
                pass
    return ProposedChanges(objects=list(created.values()), links=links, retire=retire, tasks=tasks)


def check_changes(
    changes: ProposedChanges,
    sliced: Workspace,
    object_types: dict[str, ObjectType],
    link_types: dict[str, LinkType],
) -> None:
    ontology = loaded(sliced)
    by_type = {(t.id, t.version): t for t in object_types.values()}
    by_link_type = {(t.id, t.version): t for t in link_types.values()}
    known = {o.id: o for o in ontology.objects} | {o.id: o for o in changes.objects}
    cited = {item.id: item for item in sliced.evidence}
    try:
        for obj in changes.objects:
            validate_object(obj, by_type, cited)
        for link in changes.links:
            validate_link(
                link, known.get(link.source_id), known.get(link.target_id), by_link_type, cited
            )
    except OntologyError as exc:
        raise refuse(str(exc)) from exc


async def restamp(
    session: AsyncSession, changes: ProposedChanges
) -> tuple[list[ObjectRecord], list[LinkRecord], bool]:
    """Records proposed under an earlier type version are created at the latest one."""
    latest: dict[tuple[TypeKind, str], int] = {}
    objects: list[tuple[TypeKind, str]] = [("object", o.type_id) for o in changes.objects]
    links: list[tuple[TypeKind, str]] = [("link", link.type_id) for link in changes.links]
    for kind, type_id in set(objects + links):
        current = await type_store.latest(session, kind, type_id)
        if current is not None:
            latest[(kind, type_id)] = current.version
    created = [
        o.model_copy(update={"type_version": latest.get(("object", o.type_id), o.type_version)})
        for o in changes.objects
    ]
    linked = [
        link.model_copy(
            update={"type_version": latest.get(("link", link.type_id), link.type_version)}
        )
        for link in changes.links
    ]
    return created, linked, (created, linked) != (changes.objects, changes.links)


def with_source_date(links: list[LinkRecord], cause: Cause) -> list[LinkRecord]:
    if cause.source_date is None:
        return links
    day = cause.source_date.isoformat()
    return [
        link
        if "sourceDate" in link.metadata
        else link.model_copy(update={"metadata": {**link.metadata, "sourceDate": day}})
        for link in links
    ]


async def persist_changes(
    session: AsyncSession, before: Workspace, after: Workspace, proposal_id: str, reviewer: str
) -> None:
    proposal = next(p for p in after.proposals if p.id == proposal_id)
    previous = next(p for p in before.proposals if p.id == proposal_id)
    changes = proposal.changes
    if previous.status != "pending" or proposal.status != "approved" or changes is None:
        return
    if changes.type_change is not None:
        await persist_type_change(session, changes.type_change, proposal.id, reviewer)
        return
    objects, links, restamped = await restamp(session, changes)
    cause = stamping.proposal_cause(proposal, reviewer, creates_values=bool(objects or links))
    try:
        try:
            await create_objects(session, objects, cause)
            await add_links(session, with_source_date(links, cause), cause)
        except OntologyError as exc:
            if restamped:
                raise HTTPException(409, "Type changed since the proposal") from exc
            raise
        for link in changes.retire:
            current = await session.get(LinkRow, link.id)
            if current is None or current.version != link.version:
                raise StaleRecordError("Link changed or was already retired; create a new proposal")
        await delete_records(session, "link", [link.id for link in changes.retire], cause)
    except StaleRecordError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OntologyError as exc:
        raise HTTPException(409, f"Records changed since the proposal; {exc}") from exc
