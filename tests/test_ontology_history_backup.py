from pathlib import Path
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_dataset_support import approve, create_people, finish_preview
from test_import_backup import rewrite
from test_objects import scenario_evidence, scenario_ontology
from test_proposal_ordering import (
    decide,
    lab_assertions,
    proposal_request,
    propose,
    two_objects,
)

from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_evidence
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup
from harbor.ontology_contracts import NAME_KEY
from harbor.ontology_writes import Cause, get_object
from harbor.schemas import Proposal, Workspace, WorkspaceMeta
from harbor.store import load_workspace, save_workspace_with_ontology

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
HISTORY = text(
    "SELECT kind || '|' || record_id || '|' || version || '|' || operation "
    "|| '|' || coalesce(md5(payload::text), '-') || '|' || actor || '|' || cause_kind || '|' "
    "|| cause_id FROM ontology_record_versions ORDER BY id"
)


async def history_rows(settings: Settings) -> list[str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return list(await session.scalars(HISTORY))
    finally:
        await database.close()


@pytest.fixture
async def exported(client: httpx.AsyncClient, settings: Settings, dataset_lab: None) -> Path:
    first, second = two_objects(await lab_assertions(client, settings))
    proposals = [await propose(client, first), await propose(client, second)]
    assert proposals[0].expected_version == proposals[1].expected_version
    for proposal in reversed(proposals):
        assert (await decide(client, proposal)).status_code == 200
    path = settings.data_dir / "history.json"
    await export_backup(settings, path)
    return path


async def test_history_survives_a_backup_round_trip(
    exported: Path, settings: Settings, restore_settings: Settings
) -> None:
    snapshot = read_backup(exported)
    assert snapshot.version == 21
    assert {e.cause_kind for e in snapshot.record_versions} >= {"proposal", "dataset_revision"}

    await import_backup(restore_settings, exported)

    assert await history_rows(restore_settings) == await history_rows(settings)


async def test_older_formats_restore_one_row_per_record(
    exported: Path, restore_settings: Settings
) -> None:
    snapshot = read_backup(exported)
    older = snapshot.model_copy(update={"version": 19, "record_versions": []})
    rewrite(exported, older)

    await import_backup(restore_settings, exported)

    rows = await history_rows(restore_settings)
    records = sum(
        len(o.objects) + len(o.links) + len(o.assertions)
        for o in (w.ontology for w in snapshot.workspaces)
        if o is not None
    )
    assert len(rows) == records
    assert {row.split("|")[3] for row in rows} == {"restored"}


def rejected(snapshot: Backup) -> None:
    with pytest.raises((MaintenanceError, ValidationError)):
        Backup.model_validate(snapshot.model_dump())


async def test_history_in_an_older_format_is_rejected(exported: Path) -> None:
    rejected(read_backup(exported).model_copy(update={"version": 19}))


async def test_tampered_history_is_rejected(exported: Path) -> None:
    snapshot = read_backup(exported)
    entries = snapshot.record_versions
    updated = next(i for i, e in enumerate(entries) if e.operation == "updated")
    rejected(snapshot.model_copy(update={"record_versions": entries[:updated]}))
    gap = entries[updated].model_copy(update={"version": entries[updated].version + 1})
    rejected(
        snapshot.model_copy(
            update={"record_versions": [*entries[:updated], gap, *entries[updated + 1 :]]}
        )
    )
    changed = entries[updated].model_copy(update={"payload": {"tampered": True}})
    rejected(
        snapshot.model_copy(
            update={"record_versions": [*entries[:updated], changed, *entries[updated + 1 :]]}
        )
    )
    with pytest.raises(MaintenanceError, match="belongs to a workspace outside the backup"):
        Backup.model_validate(snapshot.model_copy(update={"workspaces": []}).model_dump())


async def test_restored_backup_keeps_accepting_new_versions(
    client: httpx.AsyncClient, exported: Path, settings: Settings, restore_settings: Settings
) -> None:
    await import_backup(restore_settings, exported)
    again = settings.data_dir / "again.json"
    await export_backup(restore_settings, again)

    assert read_backup(again).record_versions == read_backup(exported).record_versions
    fixture = await create_people(client, b"id,name,country\n009,Zed,NZ\n")
    await approve(client, await finish_preview(client, settings, fixture))


async def test_a_proposal_from_a_stale_page_survives_a_round_trip(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    restore_settings: Settings,
) -> None:
    first, second = two_objects(await lab_assertions(client, settings))
    stale_request = await proposal_request(client, second)
    approved = await propose(client, first)
    assert (await decide(client, approved)).status_code == 200
    late = await client.post("/api/proposals", json=stale_request)
    assert late.status_code == 200, late.text
    assert late.json()["expected_version"] == approved.expected_version + 1
    assert (await decide(client, Proposal.model_validate(late.json()))).status_code == 200
    path = settings.data_dir / "stale.json"

    await export_backup(settings, path)
    await import_backup(restore_settings, path)

    assert await history_rows(restore_settings) == await history_rows(settings)


async def test_a_whole_workspace_replace_after_an_approval_keeps_versions_rising(
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    approver: dict[str, str],
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            stored = [
                e.model_copy(update={"file_sha256": write_evidence(settings.data_dir, e)})
                for e in scenario_evidence()
            ]
            original = Workspace(
                meta=WorkspaceMeta(title="Harbor Ledger", description="Synthetic"),
                evidence=stored,
                ontology=scenario_ontology(stored),
            )
            await save_workspace_with_ontology(session, original, Cause("test", "setup", "test"))
            original = await load_workspace(session)
    finally:
        await database.close()
    assert original.ontology is not None
    assertion = next(
        a
        for a in original.ontology.assertions
        if a.source is not None
        and a.property_name != NAME_KEY
        and next(o for o in original.ontology.objects if o.id == a.object_id).properties.get(
            a.property_name
        )
        != a.value
    )
    request = {
        "action": "select_property_value",
        "title": "Select the cited value",
        "target_id": assertion.object_id,
        "expected_version": original.meta.version,
        "evidence_ids": [assertion.source.evidence_id],
        "idempotency_key": str(uuid4()),
        "property_selection": {
            "assertion_id": assertion.id,
            "expected_object_version": 1,
            "reason": "Prefer the cited value",
        },
    }
    root = "/api/proposals"
    created = await client.post(root, json=request)
    assert created.status_code == 200, created.text
    review = await client.post(
        f"{root}/{created.json()['id']}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert review.status_code == 200, review.text
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(
                session, original, Cause("operator", "reset", "test")
            )
            current = await get_object(session, assertion.object_id)
    finally:
        await database.close()
    assert current is not None and current.version == 3
    path = settings.data_dir / "after-reset.json"

    await export_backup(settings, path)
    await import_backup(restore_settings, path)

    versions = [
        r.split("|")[2:4]
        for r in await history_rows(restore_settings)
        if r.startswith(f"object|{assertion.object_id}|")
    ]
    assert versions == [["1", "created"], ["2", "updated"], ["3", "updated"]]


async def test_format_20_requires_history_for_its_records(exported: Path) -> None:
    snapshot = read_backup(exported)
    rejected(snapshot.model_copy(update={"record_versions": []}))
    entries = snapshot.record_versions
    assertion = next(i for i, e in enumerate(entries) if e.kind == "assertion")
    bumped = entries[assertion].model_copy(update={"version": 2})
    rejected(
        snapshot.model_copy(
            update={"record_versions": [*entries[:assertion], bumped, *entries[assertion + 1 :]]}
        )
    )
