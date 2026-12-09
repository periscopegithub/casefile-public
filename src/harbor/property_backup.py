import json
from datetime import datetime

from pydantic import BaseModel, ValidationError

from harbor.import_backup import MaintenanceError
from harbor.ontology import OntologyError, validate_snapshot
from harbor.ontology_contracts import (
    NAME_KEY,
    DisplayValue,
    ObjectRecord,
    OntologySnapshot,
    PropertyAssertion,
)
from harbor.ontology_writes import stamped
from harbor.property_actions import pinned_record
from harbor.schemas import Proposal, Workspace


def snapshot_json(value: BaseModel | None) -> str:
    return json.dumps(
        value.model_dump(mode="json") if value is not None else None,
        sort_keys=True,
        allow_nan=False,
    )


def decision_time(value: str | None) -> datetime:
    try:
        result = datetime.fromisoformat(value or "")
    except ValueError as exc:
        raise MaintenanceError("Property decision timestamp is invalid") from exc
    if result.tzinfo is None:
        raise MaintenanceError("Property decision timestamp requires a timezone")
    return result


def _audit_order(workspace: Workspace, proposal: Proposal) -> tuple[int, int]:
    events = [
        (i, event)
        for i, event in enumerate(workspace.audit)
        if event.target_id == proposal.id and event.operation.startswith("action.")
    ]
    reviewed = proposal.status != "pending"
    operations = ["action.proposed"] + ([f"action.{proposal.status}"] if reviewed else [])
    if [event.operation for _, event in events] != operations:
        raise MaintenanceError("Property decision audit history is missing or inconsistent")
    proposed_index, proposed = events[0]
    created_at = decision_time(proposal.proposed_at)
    if (
        not proposal.proposed_by.strip()
        or proposed.actor != proposal.proposed_by
        or proposed.outcome != "success"
        or created_at > decision_time(proposed.created_at)
    ):
        raise MaintenanceError("Property proposer or timestamp differs from audit history")
    if not reviewed:
        if proposal.reviewed_by is not None or proposal.reviewed_at is not None:
            raise MaintenanceError("Pending property decision contains review metadata")
        return proposed_index, -1
    review_index, event = events[1]
    if (
        not proposal.reviewed_by
        or not proposal.reviewed_by.strip()
        or event.actor != proposal.reviewed_by
        or event.outcome != "success"
        or not decision_time(proposed.created_at)
        <= decision_time(proposal.reviewed_at)
        <= decision_time(event.created_at)
    ):
        raise MaintenanceError("Property reviewer or timestamp differs from audit history")
    return proposed_index, review_index


def same_candidate(decided: PropertyAssertion, retained: PropertyAssertion) -> bool:
    """A decision recorded its candidate as the proposer saw it: the stored one, perhaps not yet
    stamped (an earlier build), or without a proof or lineage the proposer could not read."""
    lineage = {key: value for key, value in retained.metadata.items() if key != "transformation"}
    stamps = ("data_source_id", "source_date", "security_level", "reference", "recorded_at")
    return (
        (decided.id, decided.object_id, decided.property_name, decided.state)
        == (retained.id, retained.object_id, retained.property_name, retained.state)
        and canonical(decided.value) == canonical(retained.value)
        and (decided.source is None or decided.source == retained.source)
        and canonical(decided.metadata) in {canonical(retained.metadata), canonical(lineage)}
        and all(
            getattr(decided, stamp) in (None, "")
            or getattr(decided, stamp) == getattr(retained, stamp)
            for stamp in stamps
        )
    )


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False)


def rewind_property_selections(workspace: Workspace) -> Workspace:
    """Validate the bindings and audit order of value selections. A stamped ontology's values
    derive from its candidates and pins; one from before data sources displays the values its
    selections chose, so those are rewound for the source checks and replayed against history."""
    proposals = [p for p in workspace.proposals if p.action == "select_property_value"]
    if any(
        p.action != "select_property_value"
        and (p.property_selection is not None or p.property_change is not None)
        for p in workspace.proposals
    ):
        raise MaintenanceError("Property snapshot belongs to a different action")
    if not proposals:
        return workspace
    ontology = workspace.ontology
    if ontology is None:
        raise MaintenanceError("Property decision ontology is missing")
    if (
        len({p.id for p in workspace.proposals}) != len(workspace.proposals)
        or len({p.idempotency_key for p in workspace.proposals}) != len(workspace.proposals)
        or len({e.id for e in workspace.audit}) != len(workspace.audit)
    ):
        raise MaintenanceError("Duplicate property decision or audit identifier")
    try:
        validate_snapshot(ontology, workspace)
    except OntologyError as exc:
        raise MaintenanceError("Property decision ontology or citation is invalid") from exc
    assertions = {a.id: a for a in ontology.assertions}
    objects = {o.id for o in ontology.objects}
    orders: dict[str, tuple[int, int]] = {}
    for proposal in proposals:
        selection, change = proposal.property_selection, proposal.property_change
        if selection is None or change is None:
            raise MaintenanceError("Property decision snapshot is missing")
        assertion = change.assertion
        retained = assertions.get(selection.assertion_id)
        proof = assertion.source
        if (
            retained is None
            or not same_candidate(assertion, retained)
            or assertion.object_id != proposal.target_id
            or proposal.target_id not in objects
            or proposal.other_id
            or len(selection.reason.strip()) < 3
            or proposal.evidence_ids != ([] if proof is None else [proof.evidence_id])
            or not 1 <= proposal.expected_version <= workspace.meta.version
            or (
                proposal.status == "approved"
                and proposal.expected_version >= workspace.meta.version
            )
            or (not change.previous.present and change.previous.value is not None)
        ):
            raise MaintenanceError("Property decision snapshot binding is invalid")
        orders[proposal.id] = _audit_order(workspace, proposal)
    creation_order = [orders[p.id][0] for p in proposals]
    if creation_order != sorted(creation_order):
        raise MaintenanceError("Property proposal creation order is invalid")
    approved = sorted(
        (p for p in proposals if p.status == "approved"), key=lambda p: orders[p.id][1]
    )
    for proposal in proposals:
        for decision in approved:
            earlier = orders[decision.id][1] < orders[proposal.id][0]
            if earlier and decision.expected_version >= proposal.expected_version:
                raise MaintenanceError(
                    "Property proposal workspace version contradicts audit order"
                )
            if earlier and decision_time(decision.reviewed_at) > decision_time(
                proposal.proposed_at
            ):
                raise MaintenanceError("Property proposal timestamp contradicts approval order")
    if stamped(ontology):
        return workspace
    return replayed(workspace, ontology, proposals, approved, orders)


def displayed(record: ObjectRecord, key: str) -> DisplayValue:
    if key == NAME_KEY:
        return DisplayValue(present=True, value=record.name)
    return DisplayValue(present=key in record.properties, value=record.properties.get(key))


def before_selection(
    current: ObjectRecord, proposal: Proposal, earlier_pin: str | None
) -> ObjectRecord:
    selection, change = proposal.property_selection, proposal.property_change
    if selection is None or change is None:
        raise MaintenanceError("Property decision snapshot is missing")
    key = change.assertion.property_name
    pinned = {k: v for k, v in current.pinned.items() if k != key}
    if earlier_pin is not None:
        pinned[key] = earlier_pin
    fields = current.model_dump()
    fields.update(
        name=change.object_name,
        name_source_id=change.object_name_source_id,
        description=change.object_description,
        description_source_id=change.object_description_source_id,
        version=selection.expected_object_version,
        pinned=pinned,
    )
    if key != NAME_KEY:
        properties = dict(current.properties)
        sources = dict(current.property_sources)
        properties.pop(key, None)
        sources.pop(key, None)
        if change.previous.present:
            properties[key] = change.previous.value
            if change.previous_source_id:
                sources[key] = change.previous_source_id
        fields.update(properties=properties, property_sources=sources)
    return ObjectRecord.model_validate(fields)


def replayed(
    workspace: Workspace,
    ontology: OntologySnapshot,
    proposals: list[Proposal],
    approved: list[Proposal],
    orders: dict[str, tuple[int, int]],
) -> Workspace:
    objects = {o.id: o for o in ontology.objects}
    states: dict[tuple[str, int], ObjectRecord] = {}
    for index in reversed(range(len(approved))):
        proposal = approved[index]
        change = proposal.property_change
        if change is None:
            raise MaintenanceError("Property decision snapshot is missing")
        key = change.assertion.property_name
        current = objects[proposal.target_id]
        states[(current.id, current.version)] = current
        earlier_pin = next(
            (
                p.property_selection.assertion_id
                for p in reversed(approved[:index])
                if p.target_id == proposal.target_id
                and p.property_selection is not None
                and p.property_change is not None
                and p.property_change.assertion.property_name == key
            ),
            None,
        )
        try:
            previous = before_selection(current, proposal, earlier_pin)
            expected = pinned_record(previous, change.assertion)
        except ValidationError as exc:
            raise MaintenanceError("Property decision record snapshot is invalid") from exc
        if snapshot_json(current) != snapshot_json(expected):
            raise MaintenanceError("Current property record differs from approved history")
        objects[current.id] = previous
    for proposal in proposals:
        selection, change = proposal.property_selection, proposal.property_change
        if selection is None or change is None:
            raise MaintenanceError("Property decision snapshot is missing")
        initial = objects[proposal.target_id]
        if initial.version != 1:
            raise MaintenanceError("Property decision history is incomplete")
        states[(initial.id, initial.version)] = initial
        preceding = [
            p
            for p in approved
            if p.target_id == proposal.target_id and orders[p.id][1] < orders[proposal.id][0]
        ]
        expected_version = 1 + len(preceding)
        previous = states.get((initial.id, expected_version))
        if (
            previous is None
            or selection.expected_object_version != expected_version
            or previous.name != change.object_name
            or previous.description != change.object_description
            or previous.description_source_id != change.object_description_source_id
            or snapshot_json(displayed(previous, change.assertion.property_name))
            != snapshot_json(change.previous)
        ):
            raise MaintenanceError("Property proposal differs from its historical object snapshot")
    baseline = workspace.model_copy(
        update={
            "ontology": ontology.model_copy(
                update={"objects": [objects[o.id] for o in ontology.objects]}
            )
        }
    )
    try:
        validate_snapshot(baseline.ontology or ontology, baseline)
    except OntologyError as exc:
        raise MaintenanceError("Historical property object is invalid") from exc
    return baseline
