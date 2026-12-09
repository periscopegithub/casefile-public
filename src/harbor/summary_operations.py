from sqlalchemy import select

from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_records import IngestionSession
from harbor.operations_contracts import SummaryConsumer
from harbor.summary_contracts import Summary
from harbor.summary_rows import SummaryRow, SummaryRunRow
from harbor.summary_run_contracts import SummaryRun
from harbor.summary_visibility import run_visible


async def summary_consumers(
    scope: IngestionSession, revisions: list[DatasetRevision]
) -> dict[str, list[SummaryConsumer]]:
    published = {item.id: item for item in revisions if item.status == "approved"}
    latest: dict[str, DatasetRevision] = {}
    for item in sorted(published.values(), key=lambda item: item.number):
        latest[item.dataset_id] = item
    names = {
        row.id: Summary.model_validate_json(row.payload_json).name
        for row in await scope.session.scalars(select(SummaryRow))
    }
    runs = [
        SummaryRun.model_validate_json(row.payload_json)
        for row in await scope.session.scalars(select(SummaryRunRow))
    ]
    latest_runs: dict[str, SummaryRun] = {}
    for run in sorted(runs, key=lambda run: (run.applied_version or 0, run.id)):
        if run.status == "published":
            latest_runs[run.summary_id] = run
    result: dict[str, list[SummaryConsumer]] = {}
    for run in sorted(latest_runs.values(), key=lambda run: (names[run.summary_id], run.id)):
        if scope.visibility.readable is not None and (
            run.input_revision_id not in published or not await run_visible(scope, run)
        ):
            continue
        pinned = published[run.input_revision_id]
        current = latest[pinned.dataset_id]
        result.setdefault(pinned.dataset_id, []).append(
            SummaryConsumer(
                summary_id=run.summary_id,
                summary_name=names[run.summary_id],
                run_id=run.id,
                definition_version=run.definition_version,
                input_revision_id=pinned.id,
                input_revision_number=pinned.number,
                latest_revision_id=current.id,
                latest_revision_number=current.number,
                newer_available=current.number > pinned.number,
            )
        )
    return result
