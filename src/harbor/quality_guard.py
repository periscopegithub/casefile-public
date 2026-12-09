from fastapi import HTTPException

from harbor.dataset_contracts import DatasetRevision, RevisionDecision
from harbor.dataset_records import IngestionSession, get_dataset
from harbor.quality_contracts import QualityReport


def quality_blocked(report: QualityReport | None) -> bool:
    return report is not None and any(
        result.severity == "blocking" and result.status != "passed" for result in report.results
    )


def check_quality_binding(value: DatasetRevision, request: RevisionDecision) -> None:
    digest = value.quality_report.digest if value.quality_report else None
    if (
        request.quality_policy_version != value.quality_policy_version
        or request.quality_report_digest != digest
    ):
        raise HTTPException(409, "Review must bind to the exact quality policy and report")


async def require_quality_publication(
    scope: IngestionSession, value: DatasetRevision, request: RevisionDecision
) -> None:
    from harbor.quality_store import get_active_policy

    dataset = await get_dataset(scope.session, value.dataset_id)
    policy = await get_active_policy(scope.session, dataset)
    if (policy.version if policy else None) != value.quality_policy_version:
        raise HTTPException(409, "Active quality policy changed; create a new preview")
    if quality_blocked(value.quality_report):
        raise HTTPException(409, "Blocking quality checks must pass before publication")
    required = {
        result.check_id
        for result in (value.quality_report.results if value.quality_report else [])
        if result.severity == "warning" and result.status != "passed"
    }
    if set(request.acknowledged_warning_ids) != required or len(
        request.acknowledged_warning_ids
    ) != len(required):
        raise HTTPException(409, "Acknowledge each warning from this exact quality report")
