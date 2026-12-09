from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import stamping
from harbor.ontology import OntologyError, validate_reference, validate_snapshot
from harbor.ontology_contracts import (
    NAME_KEY,
    DisplayValue,
    ObjectRecord,
    PropertyAssertion,
    PropertyChange,
    PropertyDecision,
)
from harbor.ontology_writes import StaleRecordError, pin_value
from harbor.requests import ProposalRequest
from harbor.schemas import Proposal, Workspace


def prepare_property_change(
    workspace: Workspace, request: ProposalRequest
) -> PropertyChange | None:
    selection = request.property_selection
    if request.action != "select_property_value":
        if selection is not None:
            raise HTTPException(422, "Property selection requires a displayed-value action")
        return None
    if selection is None or len(selection.reason.strip()) < 3 or request.other_id:
        raise HTTPException(422, "Select one existing assertion and provide a reason")
    snapshot = workspace.ontology
    if snapshot is None:
        raise HTTPException(409, "Ontology is unavailable")
    obj = next((o for o in snapshot.objects if o.id == request.target_id), None)
    assertion = next((a for a in snapshot.assertions if a.id == selection.assertion_id), None)
    if obj is None or assertion is None or assertion.object_id != obj.id:
        raise HTTPException(422, "Assertion must belong to this object")
    if obj.version != selection.expected_object_version:
        raise HTTPException(409, "Object changed; refresh before proposing")
    proof = assertion.source
    if request.evidence_ids != ([] if proof is None else [proof.evidence_id]):
        raise HTTPException(422, "Attach exactly the selected assertion's evidence")
    if proof is not None:
        try:
            validate_reference(proof, workspace)
        except OntologyError as exc:
            raise HTTPException(422, str(exc)) from exc
    key = assertion.property_name
    if key == NAME_KEY:
        previous, previous_source = DisplayValue(present=True, value=obj.name), obj.name_source_id
    else:
        previous = DisplayValue(present=key in obj.properties, value=obj.properties.get(key))
        previous_source = obj.property_sources.get(key, "") if previous.present else ""
    change = PropertyChange(
        object_name=obj.name,
        object_description=obj.description,
        previous=previous,
        assertion=assertion,
        object_name_source_id=obj.name_source_id,
        previous_source_id=previous_source,
        object_description_source_id=obj.description_source_id,
    )
    apply_property_change(workspace, change)
    return change


def pinned_record(obj: ObjectRecord, assertion: PropertyAssertion) -> ObjectRecord:
    key = assertion.property_name
    fields = obj.model_dump()
    fields["pinned"] = {**obj.pinned, key: assertion.id}
    fields["version"] = obj.version + 1
    if key == NAME_KEY:
        fields["name"] = assertion.value
        fields["name_source_id"] = assertion.data_source_id
    else:
        sources = {k: v for k, v in obj.property_sources.items() if k != key}
        if assertion.data_source_id:
            sources[key] = assertion.data_source_id
        fields["properties"] = {**obj.properties, key: assertion.value}
        fields["property_sources"] = sources
    return ObjectRecord.model_validate(fields)


def apply_property_change(workspace: Workspace, change: PropertyChange) -> Workspace:
    snapshot = workspace.ontology
    if snapshot is None:
        raise HTTPException(409, "Ontology is unavailable")
    assertion = change.assertion
    obj = next((o for o in snapshot.objects if o.id == assertion.object_id), None)
    if obj is None or all(a.id != assertion.id for a in snapshot.assertions):
        raise HTTPException(409, "Selected assertion is no longer available")
    try:
        updated = pinned_record(obj, assertion)
        ontology = snapshot.model_copy(
            update={
                "objects": [updated if o.id == obj.id else o for o in snapshot.objects],
            }
        )
        validate_snapshot(ontology, workspace)
    except (OntologyError, ValidationError) as exc:
        raise HTTPException(422, "Selected value is incompatible with the object schema") from exc
    return workspace.model_copy(update={"ontology": ontology})


def approve_property_change(workspace: Workspace, proposal: Proposal) -> Workspace:
    selection, change = proposal.property_selection, proposal.property_change
    if selection is None or change is None or workspace.ontology is None:
        raise HTTPException(409, "Property proposal snapshot is unavailable")
    obj = next((o for o in workspace.ontology.objects if o.id == proposal.target_id), None)
    if (
        obj is None
        or obj.version != selection.expected_object_version
        or change.assertion.object_id != obj.id
        or change.assertion.id != selection.assertion_id
    ):
        raise HTTPException(409, "Object or assertion changed; create a new proposal")
    return apply_property_change(workspace, change)


def property_decisions(workspace: Workspace, object_id: str) -> list[PropertyDecision]:
    return [
        PropertyDecision(
            proposal_id=p.id,
            selection=p.property_selection,
            change=p.property_change,
            status=p.status,
            proposed_by=p.proposed_by,
            reviewed_by=p.reviewed_by,
            proposed_at=p.proposed_at,
            reviewed_at=p.reviewed_at,
        )
        for p in workspace.proposals
        if p.target_id == object_id
        and p.property_selection is not None
        and p.property_change is not None
    ]


async def persist_property_change(
    session: AsyncSession, before: Workspace, after: Workspace, proposal_id: str, reviewer: str
) -> None:
    proposal = next(p for p in after.proposals if p.id == proposal_id)
    previous = next(p for p in before.proposals if p.id == proposal_id)
    selection = proposal.property_selection
    if (
        previous.status != "pending"
        or proposal.status != "approved"
        or proposal.action != "select_property_value"
        or selection is None
        or after.ontology is None
    ):
        return
    try:
        await pin_value(
            session,
            proposal.target_id,
            selection.assertion_id,
            selection.expected_object_version,
            stamping.kept_cause(reviewer, "proposal", proposal.id),
        )
    except StaleRecordError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OntologyError as exc:
        raise HTTPException(422, "Selected value is incompatible with the object schema") from exc
