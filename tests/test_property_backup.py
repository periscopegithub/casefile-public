import json
from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from dataset_backup_fixture import history_backup, restored_form
from pydantic import JsonValue, TypeAdapter
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_property_actions import property_workspace

from harbor.actions import propose, review
from harbor.config import Settings
from harbor.dataset_backup_validation import validate_datasets
from harbor.maintenance import Backup, Envelope, MaintenanceError, export_backup, import_backup
from harbor.ontology_contracts import NAME_KEY
from harbor.property_backup import rewind_property_selections
from harbor.requests import ProposalRequest
from harbor.schemas import Workspace


def select_value(workspace: Workspace, index: int, *, approve: bool | None = True) -> Workspace:
    assert workspace.ontology is not None
    assertion = workspace.ontology.assertions[index]
    obj = next(o for o in workspace.ontology.objects if o.id == assertion.object_id)
    pending = propose(
        workspace,
        ProposalRequest.model_validate(
            {
                "title": "Select retained source value",
                "action": "select_property_value",
                "target_id": obj.id,
                "expected_version": workspace.meta.version,
                "evidence_ids": [assertion.source.evidence_id],
                "idempotency_key": str(uuid4()),
                "property_selection": {
                    "assertion_id": assertion.id,
                    "expected_object_version": obj.version,
                    "reason": "Prefer this retained source",
                },
            }
        ),
        "investigator",
    )
    if approve is None:
        return pending
    return review(pending, pending.proposals[-1].id, "reviewer", approve=approve)


def selected_backup() -> Backup:
    snapshot = history_backup()
    return snapshot.model_copy(update={"workspaces": [select_value(snapshot.workspaces[0], -1)]})


def tampered(workspace: Workspace, path: str, value: JsonValue) -> Workspace:
    values = TypeAdapter(JsonValue).validate_json(workspace.model_dump_json())
    target: JsonValue = values
    parts = path.split(".")
    for part in parts[:-1]:
        if part.isdigit():
            assert isinstance(target, list)
            target = target[int(part)]
        else:
            assert isinstance(target, dict)
            target = target[part]
    assert isinstance(target, dict)
    target[parts[-1]] = value
    return Workspace.model_validate(values)


def test_approved_selection_passes_dataset_source_validation() -> None:
    # Given a real approval changing the imported age from 30 to 31.
    snapshot = selected_backup()
    # When the retained import history is validated.
    validate_datasets(
        snapshot, snapshot.workspaces, {k: b64decode(v) for k, v in snapshot.files.items()}
    )
    # Then the chosen value coexists with the original assertions.
    ontology = snapshot.workspaces[0].ontology
    assert ontology is not None
    assert ontology.objects[0].properties["age"] == 31
    assert [a.value for a in ontology.assertions] == [30, 40, 31]


@pytest.mark.anyio
async def test_real_approval_survives_restore(tmp_path: Path, restore_settings: Settings) -> None:
    # Given approved, stale rejected and pending snapshots across two selections.
    snapshot = selected_backup()
    workspace = select_value(snapshot.workspaces[0], 0, approve=None)
    stale = workspace.proposals[-1].id
    workspace = select_value(workspace, 0)
    workspace = review(workspace, stale, "reviewer", approve=False)
    workspace = select_value(workspace, -1)
    workspace = select_value(workspace, 0, approve=None)
    snapshot = snapshot.model_copy(update={"workspaces": [workspace]})
    source = tmp_path / "property.json"
    rewrite(source, snapshot)
    # When the archive is restored into a fresh schema and exported.
    await import_backup(restore_settings, source)
    destination = tmp_path / "roundtrip.json"
    await export_backup(restore_settings, destination)
    # Then choices, history and immutable sources survive together.
    restored = read_backup(destination)
    result = restored.workspaces[0]
    expected = restored_form(snapshot, restored).workspaces[0]
    assert result.proposals == workspace.proposals
    assert result.audit == workspace.audit
    assert result.ontology is not None and expected.ontology is not None
    for field in ("objects", "assertions", "links", "object_types", "link_types"):
        assert sorted(getattr(result.ontology, field), key=lambda r: r.id) == sorted(
            getattr(expected.ontology, field), key=lambda r: r.id
        )
    assert result.evidence == expected.evidence
    validate_datasets(
        restored, restored.workspaces, {k: b64decode(v) for k, v in restored.files.items()}
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("proposed_by", "forged"),
        ("reviewed_by", "forged"),
        ("proposed_at", None),
        ("proposed_at", "2099-01-01T00:00:00+00:00"),
        ("proposed_at", "2026-01-01T00:00:00"),
        ("reviewed_at", "invalid"),
        ("expected_version", 999),
        ("expected_version", 1),
        ("target_id", "foreign"),
        ("other_id", "unexpected"),
        ("evidence_ids", []),
        ("property_selection", None),
        ("property_change", None),
        ("status", "approved"),
        ("action", "create_task"),
    ],
)
@pytest.mark.anyio
async def test_proposal_tampering_rejected_before_database(
    tmp_path: Path,
    field: str,
    value: str | int | list[str] | None,
) -> None:
    # Given an unchanged imported catalog and a forged pending selection snapshot.
    snapshot = history_backup()
    workspace = select_value(snapshot.workspaces[0], -1, approve=None)
    proposal = workspace.proposals[0].model_copy(update={field: value})
    workspace = workspace.model_copy(update={"proposals": [proposal]})
    source = tmp_path / "tampered.json"
    rewrite(source, snapshot.model_copy(update={"workspaces": [workspace]}))
    config = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restore")
    # When / Then integrity checks reject before accessing any database or files.
    with pytest.raises(MaintenanceError):
        await import_backup(config, source)
    assert not config.data_dir.exists()


@pytest.mark.parametrize(
    "path,value",
    [
        ("proposals.0.property_change.previous.value", 999),
        ("proposals.0.property_change.previous.present", False),
        ("proposals.0.property_change.object_name", "forged"),
        ("proposals.0.property_change.object_description", "forged"),
        ("proposals.0.property_change.object_description_source_id", "seed-forged"),
        ("proposals.0.property_change.assertion.value", 999),
        ("proposals.0.property_change.assertion.source.quote", "forged"),
        ("proposals.0.property_change.assertion.source.locator", "CSV row 9"),
        ("proposals.0.property_change.assertion.metadata.revision_id", "revision-9"),
        ("proposals.0.property_change.assertion.data_source_id", "seed-forged"),
        ("proposals.0.property_selection.expected_object_version", 2),
        ("proposals.0.property_selection.assertion_id", "foreign"),
        ("proposals.0.property_selection.reason", "   "),
        ("audit", []),
        ("audit.1.actor", "forged"),
        ("audit.1.outcome", "failed"),
        ("audit.1.created_at", "2000-01-01T00:00:00+00:00"),
        ("proposals.0.reviewed_at", "2000-01-01T00:00:00+00:00"),
        ("ontology.objects.0.properties.age", 999),
        ("ontology.objects.0.name", "forged"),
        ("ontology.assertions.0.value", 999),
    ],
)
def test_approved_history_tampering_rejected(path: str, value: JsonValue) -> None:
    # Given a legitimate approved selection and a changed inner record.
    snapshot = selected_backup()
    workspace = tampered(snapshot.workspaces[0], path, value)
    # When / Then neither a forged choice nor a changed source can authorize restore.
    with pytest.raises(MaintenanceError):
        validate_datasets(
            snapshot, [workspace], {k: b64decode(v) for k, v in snapshot.files.items()}
        )


@pytest.mark.parametrize(
    "path,value",
    [
        ("proposals.1.property_change.object_name", "forged"),
        ("proposals.1.property_change.object_description", "forged"),
        ("proposals.1.property_change.object_description_source_id", "seed-forged"),
        ("proposals.1.property_change.previous.value", 999),
    ],
)
def test_pending_history_tampering_rejected(path: str, value: JsonValue) -> None:
    # Given an approved selection and a pending one proposed after it, recording the object as
    # the approval left it, and a forged part of that record.
    snapshot = selected_backup()
    pending = select_value(snapshot.workspaces[0], 0, approve=None)
    assert [p.status for p in pending.proposals] == ["approved", "pending"]
    workspace = tampered(pending, path, value)
    # When / Then the pending decision is checked against the history it was proposed on.
    with pytest.raises(
        MaintenanceError, match="^Property proposal differs from its historical object snapshot$"
    ):
        validate_datasets(
            snapshot, [workspace], {k: b64decode(v) for k, v in snapshot.files.items()}
        )


def test_an_approved_selection_rewinds_to_the_description_source_it_recorded() -> None:
    # Given a legitimate approved selection whose decision names a description source the
    # object never had.
    snapshot = selected_backup()
    path = "proposals.0.property_change.object_description_source_id"
    workspace = tampered(snapshot.workspaces[0], path, "seed-forged")
    # When / Then the selection rewinds to the record it recorded, description source included,
    # and re-applying it no longer gives the current record.
    with pytest.raises(
        MaintenanceError, match="^Current property record differs from approved history$"
    ):
        rewind_property_selections(workspace)


@pytest.mark.parametrize("corruption", ["duplicate", "order", "version", "boolean"])
def test_selection_history_rejects_ambiguous_snapshots(corruption: str) -> None:
    # Given two real approvals and a pending selection against their final state.
    workspace = selected_backup().workspaces[0]
    workspace = select_value(workspace, 0)
    workspace = select_value(workspace, -1, approve=None)
    values = workspace.model_dump()
    if corruption == "duplicate":
        values["proposals"].append(values["proposals"][0])
    if corruption == "order":
        values["audit"].reverse()
    if corruption == "version":
        values["proposals"][1]["expected_version"] = values["proposals"][0]["expected_version"]
    if corruption == "boolean":
        values["ontology"]["objects"][0]["properties"]["age"] = 0
        values["proposals"] = [values["proposals"][-1]]
        values["ontology"]["objects"][0]["version"] = 1
        values["proposals"][0]["property_selection"]["expected_object_version"] = 1
        values["proposals"][0]["property_change"]["previous"]["value"] = False
    # When / Then duplicates, conflicting chronology and false-as-zero are rejected.
    with pytest.raises(MaintenanceError):
        rewind_property_selections(Workspace.model_validate(values))


def test_a_name_selection_rewinds_to_the_exact_original_record() -> None:
    # Given a name candidate for S001 whose proof is one of S001's retained source quotes.
    workspace = property_workspace()
    assert workspace.ontology is not None
    assertion = next(a for a in workspace.ontology.assertions if a.object_id == "S001")
    assert assertion.source is not None
    assertion = assertion.model_copy(
        update={"id": "text-selection", "property_name": NAME_KEY, "value": assertion.source.quote}
    )
    workspace = workspace.model_copy(
        update={
            "ontology": workspace.ontology.model_copy(
                update={"assertions": [*workspace.ontology.assertions, assertion]}
            )
        }
    )
    # When the name is selected and approved, which pins it.
    selected = select_value(workspace, -1)
    assert selected.ontology is not None
    assert [o.pinned for o in selected.ontology.objects if o.id == "S001"] == [
        {NAME_KEY: "text-selection"}
    ]
    # Then rewinding recovers the exact original record: its name, version and no pin.
    assert rewind_property_selections(selected).ontology == workspace.ontology


@pytest.mark.anyio
async def test_legacy_seven_without_property_fields_restores(
    tmp_path: Path,
    restore_settings: Settings,
) -> None:
    # Given a version-seven archive with no E7 proposal fields.
    snapshot = history_backup().model_copy(update={"version": 7})
    workspace = snapshot.workspaces[0]
    pending = propose(
        workspace,
        ProposalRequest(
            title="Legacy task",
            action="create_task",
            expected_version=workspace.meta.version,
            evidence_ids=[],
            idempotency_key="legacy-task",
        ),
        "reviewer",
    )
    values = snapshot.model_copy(update={"workspaces": [pending]}).model_dump()
    proposal = values["workspaces"][0]["proposals"][0]
    for field in ("property_selection", "property_change", "proposed_at", "reviewed_at"):
        proposal.pop(field)
    source = tmp_path / "legacy.json"
    payload = json.dumps(values, default=str)
    source.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )
    # When restored and exported using the current format.
    await import_backup(restore_settings, source)
    destination = tmp_path / "legacy-export.json"
    await export_backup(restore_settings, destination)
    # Then the old proposal remains readable without invented property history.
    restored = read_backup(destination)
    assert restored.version == 21
    assert restored.workspaces[0].proposals[0].property_change is None
