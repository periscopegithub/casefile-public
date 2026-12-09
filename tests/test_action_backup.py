from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_action_engine import decide, organization, person_and_quote, propose
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite

from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROOT = "/api"
DUMPS = {
    "versions": "SELECT id||version||request_id||md5(payload::text)||created_by "
    "FROM action_type_versions ORDER BY 1",
    "states": "SELECT id||coalesce(active_version,0)||revision FROM action_type_states ORDER BY 1",
    "activations": "SELECT action_type_id||request_id||coalesce(version,0)||"
    "coalesce(previous_version,0)||actor FROM action_type_activations ORDER BY seq",
    "history": "SELECT kind||record_id||version||operation||cause_id "
    "FROM ontology_record_versions ORDER BY id",
}
EMPLOYMENT: dict[str, Any] = {
    "id": "record_employment",
    "label": "Record employment",
    "parameters": [
        {"name": "person", "label": "Person", "kind": "object", "object_types": ["person"]},
        {
            "name": "employer",
            "label": "Employer",
            "kind": "object",
            "object_types": ["organization"],
        },
    ],
    "edits": [
        {"op": "create_link", "type": "employed", "source": "$person", "target": "$employer"}
    ],
    "evidence": {"min_sources": 1, "quote_required": True},
}


async def dumps(settings: Settings) -> dict[str, list[str]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return {name: list(await session.scalars(text(sql))) for name, sql in DUMPS.items()}
    finally:
        await database.close()


async def activate(client: httpx.AsyncClient, version: int | None, expected: int | None) -> None:
    response = await client.post(
        f"{ROOT}/action-types/record_employment/activation",
        json={"request_id": str(uuid4()), "version": version, "expected_active_version": expected},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text


@pytest.fixture
async def exported(client: httpx.AsyncClient, settings: Settings, dataset_lab: None) -> Path:
    value, person, org, quote = await organization(client, settings)
    evidence = person_and_quote(value)[1]
    for label in ["Record employment", "Record employment (revised)"]:
        saved = await client.post(
            f"{ROOT}/action-types/record_employment/versions",
            json={"request_id": str(uuid4()), "definition": EMPLOYMENT | {"label": label}},
        )
        assert saved.status_code == 201, saved.text
    await activate(client, 1, None)
    await activate(client, 2, 1)
    proposed = await propose(
        client,
        {
            "action": "record_employment",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"person": person, "employer": org},
        },
    )
    assert (await decide(client, proposed.json()["id"])).status_code == 200
    link = proposed.json()["changes"]["links"][0]["id"]
    retire = await propose(
        client,
        {
            "action": "retire_link",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"link": link, "reason": "Recorded in error"},
        },
    )
    assert (await decide(client, retire.json()["id"])).status_code == 200
    path = settings.data_dir / "actions.json"
    await export_backup(settings, path)
    return path


async def test_action_types_survive_a_round_trip(
    exported: Path, settings: Settings, restore_settings: Settings
) -> None:
    snapshot = read_backup(exported)
    assert snapshot.version == 21
    assert len(snapshot.action_type_versions) == 2 and len(snapshot.action_type_activations) == 2

    await import_backup(restore_settings, exported)

    assert await dumps(restore_settings) == await dumps(settings)


def rejected(snapshot: Backup, reason: str) -> None:
    with pytest.raises((MaintenanceError, ValidationError), match=reason):
        Backup.model_validate(snapshot.model_dump())


async def test_tampered_action_types_are_rejected(exported: Path) -> None:
    snapshot = read_backup(exported)
    versions, states = snapshot.action_type_versions, snapshot.action_type_states
    rejected(snapshot.model_copy(update={"version": 20}), "require backup format 21")
    bad = versions[0].definition.model_copy(
        update={"parameters": versions[0].definition.parameters[:1]}
    )
    rejected(
        snapshot.model_copy(
            update={
                "action_type_versions": [
                    versions[0].model_copy(update={"definition": bad}),
                    versions[1],
                ]
            }
        ),
        "Action type definition is invalid",
    )
    rejected(
        snapshot.model_copy(
            update={"action_type_states": [states[0].model_copy(update={"active_version": 3})]}
        ),
        "state differs from its activation history",
    )
    rejected(
        snapshot.model_copy(update={"action_type_versions": versions[1:]}),
        "numbered from 1",
    )
    rejected(
        snapshot.model_copy(
            update={"action_type_activations": snapshot.action_type_activations[:1]}
        ),
        "state differs from its activation history",
    )
    workspaces = []
    for value in snapshot.workspaces:
        proposals = []
        for proposal in value.proposals:
            if proposal.action == "record_employment" and proposal.changes:
                links = [proposal.changes.links[0].model_copy(update={"id": str(uuid4())})]
                proposal = proposal.model_copy(
                    update={"changes": proposal.changes.model_copy(update={"links": links})}
                )
            proposals.append(proposal)
        workspaces.append(value.model_copy(update={"proposals": proposals}))
    rejected(
        snapshot.model_copy(update={"workspaces": workspaces}),
        "Approved proposal changes are missing from record history",
    )


async def test_versions_that_no_longer_fit_the_types_still_restore(exported: Path) -> None:
    snapshot = read_backup(exported)
    first, second = snapshot.action_type_versions
    edits = [first.definition.edits[0].model_copy(update={"type": "former_employment"})]
    retired = first.definition.model_copy(update={"edits": edits})
    Backup.model_validate(
        snapshot.model_copy(
            update={
                "action_type_versions": [first.model_copy(update={"definition": retired}), second]
            }
        ).model_dump()
    )


async def test_format_20_backups_without_action_types_still_restore(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None, restore_settings: Settings
) -> None:
    await organization(client, settings)
    path = settings.data_dir / "builtins.json"
    await export_backup(settings, path)
    snapshot = read_backup(path)
    assert not snapshot.action_type_versions
    rewrite(path, snapshot.model_copy(update={"version": 20}))

    await import_backup(restore_settings, path)

    assert (await dumps(restore_settings))["history"] == (await dumps(settings))["history"]
