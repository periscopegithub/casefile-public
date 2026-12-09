from collections.abc import Mapping
from typing import Literal
from uuid import uuid4

import httpx
import org_fixture
from test_dataset_support import PREFIX, workspace

from harbor.dataset_contracts import Dataset, DatasetRevision, RevisionDecision


async def activate_policy(
    client: httpx.AsyncClient,
    dataset: Dataset,
    severity: Literal["blocking", "warning"],
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> int:
    response = await client.post(
        f"{PREFIX}/{dataset.id}/quality-policies",
        json={
            "name": "Country completeness",
            "request_id": str(uuid4()),
            "checks": [
                {
                    "id": "country-required",
                    "name": "Country required",
                    "kind": "required",
                    "property_name": "country",
                    "severity": severity,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    version = response.json()["version"]
    current = await workspace(client)
    pointer = await client.get(f"{PREFIX}/{dataset.id}/quality-policy")
    response = await client.post(
        f"{PREFIX}/{dataset.id}/quality-policies/{version}/activate",
        json={
            "request_id": str(uuid4()),
            "expected_version": current.meta.version,
            "expected_active_version": pointer.json()["active_version"],
            "acknowledged": True,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return version


def quality_decision(value: DatasetRevision) -> RevisionDecision:
    return RevisionDecision(
        source_sha256=value.source_sha256,
        mapping_version=value.mapping_version,
        preview_digest=value.preview_digest,
        expected_version=value.expected_version,
        request_id=uuid4(),
        acknowledged=True,
        pipeline=value.pipeline,
        engine_version=value.engine_version,
        output_sha256=value.output_sha256,
        reference_manifest=value.reference_manifest,
        quality_policy_version=value.quality_policy_version,
        quality_report_digest=value.quality_report.digest if value.quality_report else None,
    )
