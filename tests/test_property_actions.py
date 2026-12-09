from test_objects import HYPOTHESES, scenario_evidence, scenario_ontology

from harbor.actions import propose, review
from harbor.requests import ProposalRequest
from harbor.schemas import Workspace, WorkspaceMeta


def property_workspace() -> Workspace:
    evidence = scenario_evidence()
    snapshot = scenario_ontology(evidence)
    objects = [
        obj.model_copy(update={"properties": {"declared_crates": 120}}) if obj.id == "S001" else obj
        for obj in snapshot.objects
    ]
    return Workspace(
        meta=WorkspaceMeta(title="Operation Harbor Ledger"),
        evidence=evidence,
        hypotheses=list(HYPOTHESES),
        ontology=snapshot.model_copy(update={"objects": objects}),
    )


def property_request() -> ProposalRequest:
    return ProposalRequest.model_validate(
        {
            "title": "Use the revised manifest count",
            "action": "select_property_value",
            "target_id": "S001",
            "expected_version": 1,
            "evidence_ids": ["E008"],
            "idempotency_key": "property-one",
            "property_selection": {
                "assertion_id": "S001:declared_crates:E008",
                "expected_object_version": 1,
                "reason": "Display the revised count while preserving both manifests.",
            },
        }
    )


def test_property_proposal_does_not_change_displayed_value() -> None:
    # Given an object with two conflicting source assertions.
    workspace = property_workspace()
    # When an investigator proposes an existing assertion.
    result = propose(workspace, property_request(), "investigator")
    # Then only a reviewable snapshot is created, not a task or catalog update.
    assert result.ontology == workspace.ontology
    assert result.tasks == []
    change = result.proposals[0].property_change
    assert change is not None
    assert change.previous.present and change.previous.value == 120
    assert change.assertion.value == 92


def test_property_approval_preserves_assertions_and_records_decision() -> None:
    # Given a pending displayed-value proposal.
    workspace = property_workspace()
    pending = propose(workspace, property_request(), "investigator")
    # When a reviewer approves it.
    result = review(pending, pending.proposals[0].id, "reviewer", approve=True)
    # Then the catalog changes once and the source assertions remain unchanged.
    assert result.ontology is not None and workspace.ontology is not None
    obj = next(o for o in result.ontology.objects if o.id == "S001")
    assert obj.properties["declared_crates"] == 92 and obj.version == 2
    assert result.ontology.assertions == workspace.ontology.assertions
    assert result.meta.version == 2 and result.tasks == []
    assert result.proposals[0].reviewed_at is not None
    assert review(result, result.proposals[0].id, "reviewer", approve=True) == result


def test_property_proposal_survives_unrelated_workspace_changes() -> None:
    # Given a pending proposal after a different action advanced the workspace version.
    pending = propose(property_workspace(), property_request(), "investigator")
    later = pending.model_copy(update={"meta": pending.meta.model_copy(update={"version": 2})})
    # When the reviewer approves it.
    approved = review(later, later.proposals[0].id, "reviewer", approve=True)
    # Then only the object it targets decides staleness.
    assert approved.ontology is not None
    obj = next(o for o in approved.ontology.objects if o.id == "S001")
    assert obj.properties["declared_crates"] == 92 and obj.version == 2
    assert approved.meta.version == 3
    rejected = review(later, later.proposals[0].id, "reviewer", approve=False)
    assert rejected.ontology == later.ontology and rejected.meta.version == 2
