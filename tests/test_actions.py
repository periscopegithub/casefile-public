import pytest
from fastapi import HTTPException
from test_objects import HYPOTHESES, scenario_evidence, scenario_ontology

from harbor.actions import propose, review
from harbor.requests import ProposalRequest
from harbor.schemas import Workspace, WorkspaceMeta


def scenario() -> Workspace:
    evidence = scenario_evidence()
    return Workspace(
        meta=WorkspaceMeta(title="Operation Harbor Ledger"),
        evidence=evidence,
        hypotheses=list(HYPOTHESES),
        ontology=scenario_ontology(evidence),
    )


def test_approval_is_idempotent_and_unrelated_proposals_approve_in_any_order() -> None:
    workspace = scenario()
    request = ProposalRequest(
        title="Review scale logs",
        action="create_task",
        expected_version=1,
        evidence_ids=["E010"],
        idempotency_key="request-one",
    )
    proposed = propose(workspace, request, "investigator")
    proposed = propose(
        proposed, request.model_copy(update={"idempotency_key": "request-two"}), "investigator"
    )
    second = review(proposed, proposed.proposals[1].id, "reviewer", approve=True)
    assert review(second, proposed.proposals[1].id, "reviewer", approve=True) == second
    both = review(second, proposed.proposals[0].id, "reviewer", approve=True)
    assert [t.id for t in both.tasks] == [proposed.proposals[1].id, proposed.proposals[0].id]
    assert both.meta.version == 3


def test_completing_a_finished_task_is_refused() -> None:
    workspace = scenario()
    create = ProposalRequest(
        title="Review scale logs",
        action="create_task",
        expected_version=1,
        evidence_ids=["E010"],
        idempotency_key="create-task",
    )
    created = propose(workspace, create, "investigator")
    created = review(created, created.proposals[0].id, "reviewer", approve=True)
    task_id = created.tasks[0].id
    complete = create.model_copy(
        update={
            "action": "complete_task",
            "target_id": task_id,
            "idempotency_key": "complete-first",
        }
    )
    pending = propose(created, complete, "investigator")
    pending = propose(
        pending, complete.model_copy(update={"idempotency_key": "complete-second"}), "i"
    )
    done = review(pending, pending.proposals[1].id, "reviewer", approve=True)
    with pytest.raises(HTTPException) as caught:
        review(done, pending.proposals[2].id, "reviewer", approve=True)
    assert caught.value.status_code == 409


def test_proposals_cannot_claim_a_future_workspace_version() -> None:
    workspace = scenario()
    request = ProposalRequest(
        title="Review scale logs",
        action="create_task",
        expected_version=2,
        evidence_ids=["E010"],
        idempotency_key="future-version",
    )
    with pytest.raises(HTTPException) as caught:
        propose(workspace, request, "investigator")
    assert caught.value.status_code == 409


def test_merge_is_reversible_and_preserves_sources() -> None:
    workspace = scenario()
    request = ProposalRequest(
        title="Review duplicate record",
        action="merge_entities",
        target_id="P001",
        other_id="P002",
        expected_version=1,
        evidence_ids=["E001"],
        idempotency_key="merge-one",
    )
    proposed = propose(workspace, request, "investigator")
    merged = review(proposed, proposed.proposals[0].id, "reviewer", approve=True)
    assert merged.merges == {"P002": "P001"}
    undo = request.model_copy(
        update={
            "action": "unmerge_entities",
            "target_id": "P002",
            "expected_version": 2,
            "idempotency_key": "undo-one",
        }
    )
    proposed = propose(merged, undo, "investigator")
    restored = review(proposed, proposed.proposals[-1].id, "reviewer", approve=True)
    assert restored.merges == {}
    assert restored.evidence == workspace.evidence
