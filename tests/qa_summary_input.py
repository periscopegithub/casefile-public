from typing import Final
from uuid import uuid4

import httpx
import org_fixture

from harbor.config import Settings
from harbor.dataset_contracts import (
    Dataset,
    DatasetRevision,
    DatasetUpload,
    MappingVersion,
    RevisionDecision,
)
from harbor.main import create_app
from harbor.schemas import Workspace
from harbor.worker import run_worker

ACCOUNTS: Final = (
    b"id,name,number,bank\nX101,Account 101,101,Harbour Bank\nX102,Account 102,102,Harbour Bank\n"
)


def checked(response: httpx.Response, status: int) -> httpx.Response:
    if response.status_code != status:
        raise RuntimeError(f"{response.request.url.path}: {response.status_code} {response.text}")
    return response


async def prepare_summary_input(
    settings: Settings, *, approver: str = org_fixture.APPROVER
) -> DatasetRevision:
    """local-developer drafts the revision; another person approves it (Task 14 D-14)."""
    if approver == org_fixture.APPROVER:
        await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    config = org_fixture.development_settings(settings)
    app = create_app(config)
    token = settings.development_token.get_secret_value()
    deciding = {"Authorization": f"Bearer {org_fixture.token_for(config, approver)}"}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            response = await client.post(
                "/api/datasets",
                json={
                    "name": "Accounts",
                    "kind": "object",
                    "type_id": "account",
                    "request_id": str(uuid4()),
                },
            )
            dataset = Dataset.model_validate_json(checked(response, 201).content)
            path = f"/api/datasets/{dataset.id}"
            response = await client.post(
                f"{path}/mappings",
                json={
                    "source_id_field": "id",
                    "display_name_field": "name",
                    "properties": {"number": "number", "bank": "bank"},
                    "request_id": str(uuid4()),
                },
            )
            mapping = MappingVersion.model_validate_json(checked(response, 201).content)
            response = await client.post(
                f"{path}/uploads?filename=accounts.csv",
                content=ACCOUNTS,
                headers={"Content-Type": "text/csv"},
            )
            upload = DatasetUpload.model_validate_json(checked(response, 201).content)
            response = await client.get("/api/workspace")
            workspace = Workspace.model_validate_json(checked(response, 200).content)
            response = await client.post(
                f"{path}/previews",
                json={
                    "upload_id": upload.id,
                    "mapping_version": mapping.version,
                    "expected_version": workspace.meta.version,
                    "request_id": str(uuid4()),
                },
            )
            queued = DatasetRevision.model_validate_json(checked(response, 202).content)
            await run_worker(settings, once=True)
            response = await client.get(f"{path}/revisions/{queued.id}")
            ready = DatasetRevision.model_validate_json(checked(response, 200).content)
            decision = RevisionDecision(
                source_sha256=ready.source_sha256,
                mapping_version=ready.mapping_version,
                preview_digest=ready.preview_digest,
                expected_version=ready.expected_version,
                request_id=uuid4(),
                acknowledged=True,
            )
            response = await client.post(
                f"{path}/revisions/{ready.id}/approve",
                json=decision.model_dump(mode="json"),
                headers=deciding,
            )
            return DatasetRevision.model_validate_json(checked(response, 200).content)
