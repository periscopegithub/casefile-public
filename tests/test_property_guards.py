from uuid import uuid4

import pytest
from fastapi import HTTPException
from test_property_actions import property_request, property_workspace

from harbor.actions import propose, review
from harbor.ontology_contracts import DisplayValue, PropertyDefinition


@pytest.mark.parametrize(
    "field,value",
    [
        ("target_id", "unknown-object"),
        ("other_id", "S002"),
        ("evidence_ids", []),
        ("evidence_ids", ["E001"]),
        ("action", "create_task"),
        ("property_selection", None),
    ],
)
def test_invalid_binding_rejects_property_proposal(
    field: str, value: str | list[str] | None
) -> None:
    request = property_request().model_copy(update={field: value})
    with pytest.raises(HTTPException) as caught:
        propose(property_workspace(), request, "investigator")
    assert caught.value.status_code == 422


@pytest.mark.parametrize(
    "field,value,status",
    [
        ("assertion_id", "another-source", 422),
        ("expected_object_version", 99, 409),
        ("reason", "   ", 422),
    ],
)
def test_invalid_selection_rejects_proposal(field: str, value: str | int, status: int) -> None:
    request = property_request()
    assert request.property_selection is not None
    request = request.model_copy(
        update={
            "property_selection": request.property_selection.model_copy(update={field: value}),
        }
    )
    with pytest.raises(HTTPException) as caught:
        propose(property_workspace(), request, "investigator")
    assert caught.value.status_code == status


def test_property_idempotency_binds_actor_reason_and_assertion() -> None:
    request = property_request()
    pending = propose(property_workspace(), request, "investigator")
    assert propose(pending, request, "investigator") == pending
    with pytest.raises(HTTPException):
        propose(pending, request, "someone-else")
    assert request.property_selection is not None
    changed = request.model_copy(
        update={
            "property_selection": request.property_selection.model_copy(
                update={"reason": "A different reason"},
            )
        }
    )
    with pytest.raises(HTTPException):
        propose(pending, changed, "investigator")


def test_object_version_change_blocks_approval_even_without_workspace_version_change() -> None:
    pending = propose(property_workspace(), property_request(), "investigator")
    assert pending.ontology is not None
    snapshot = pending.ontology.model_copy(
        update={
            "objects": [
                o.model_copy(update={"version": 2}) if o.id == "S001" else o
                for o in pending.ontology.objects
            ]
        }
    )
    changed = pending.model_copy(update={"ontology": snapshot})
    with pytest.raises(HTTPException) as caught:
        review(changed, pending.proposals[0].id, "reviewer", approve=True)
    assert caught.value.status_code == 409


@pytest.mark.parametrize("present,value", [(False, None), (True, None), (True, 0)])
def test_history_distinguishes_missing_null_and_zero(present: bool, value: int | None) -> None:
    workspace = property_workspace()
    assert workspace.ontology is not None
    snapshot = workspace.ontology.model_copy(
        update={
            "objects": [
                o.model_copy(update={"properties": {"declared_crates": value} if present else {}})
                if o.id == "S001"
                else o
                for o in workspace.ontology.objects
            ],
            "object_types": [
                t.model_copy(
                    update={
                        "properties": [
                            PropertyDefinition(
                                name="declared_crates",
                                label="Declared crates",
                                kind="integer",
                                nullable=True,
                            )
                            if p.name == "declared_crates"
                            else p
                            for p in t.properties
                        ]
                    }
                )
                if t.id == "shipment"
                else t
                for t in workspace.ontology.object_types
            ],
        }
    )
    pending = propose(workspace.model_copy(update={"ontology": snapshot}), property_request(), "i")
    change = pending.proposals[0].property_change
    assert change is not None and change.previous == DisplayValue(present=present, value=value)


def test_competing_proposals_allow_only_one_approval() -> None:
    request = property_request()
    pending = propose(property_workspace(), request, "i")
    pending = propose(pending, request.model_copy(update={"idempotency_key": str(uuid4())}), "i")
    approved = review(pending, pending.proposals[0].id, "r", approve=True)
    with pytest.raises(HTTPException) as caught:
        review(approved, pending.proposals[1].id, "r", approve=True)
    assert caught.value.status_code == 409
