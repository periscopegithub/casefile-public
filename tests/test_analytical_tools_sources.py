from base64 import b64decode
from dataclasses import replace
from typing import Final
from uuid import uuid4

import pytest
from sqlalchemy import delete
from test_analytical_tools_support import AnalyticalLab, populate
from test_join_backup_fixtures import joined_history
from test_summary_backup_result import ready_history

from harbor.analytical_contracts import AnalyticalToolCall, SourceReference, SummaryReference
from harbor.analytical_tools import execute_tool
from harbor.dataset_rows import DatasetRevisionRow, DatasetRow, DatasetUploadRow
from harbor.maintenance import Backup
from harbor.summary_backup import BackupSummaryRun
from harbor.summary_review import publication_sha256
from harbor.summary_rows import SummaryRow, SummaryRunRow, SummaryVersionRow
from harbor.summary_run_contracts import canonical_sha256

pytestmark: Final = pytest.mark.anyio
pytest_plugins: Final = ["test_analytical_tools_support"]


def joined_archive(lab: AnalyticalLab) -> Backup:
    joined = joined_history()
    archive = lab.archive.model_copy(
        update={
            name: getattr(joined, name)
            for name in (
                "workspaces",
                "datasets",
                "dataset_uploads",
                "dataset_mappings",
                "dataset_revisions",
                "dataset_identities",
                "pipelines",
                "pipeline_versions",
                "files",
            )
        }
    )
    definition = archive.summary_versions[0].model_copy(update={"dataset_id": "joined-people"})
    run = archive.summary_runs[0].run.model_copy(
        update={
            "dataset_id": "joined-people",
            "input_revision_id": "joined-revision",
        }
    )
    archive = ready_history(
        archive.model_copy(
            update={
                "summary_versions": [definition],
                "summary_runs": [BackupSummaryRun(run=run)],
            }
        )
    )
    run = archive.summary_runs[0].run.model_copy(update={"status": "published"})
    return archive.model_copy(
        update={
            "summary_runs": [
                BackupSummaryRun(
                    run=run,
                    publication_sha256=publication_sha256(run),
                )
            ]
        }
    )


def install_archive(lab: AnalyticalLab, archive: Backup) -> AnalyticalLab:
    for table in (
        SummaryRunRow,
        SummaryVersionRow,
        SummaryRow,
        DatasetRevisionRow,
        DatasetUploadRow,
        DatasetRow,
    ):
        lab.database.execute(delete(table))
    lab.database.expunge_all()
    populate(lab.database, archive)
    for digest, content in archive.files.items():
        (lab.scope.settings.data_dir / "evidence" / digest).write_bytes(b64decode(content))
    return replace(lab, scope=replace(lab.scope, workspace=archive.workspaces[0]), archive=archive)


async def test_joined_group_and_measure_contributions(analytical_lab: AnalyticalLab) -> None:
    lab = install_archive(analytical_lab, joined_archive(analytical_lab))
    call = AnalyticalToolCall(
        tool="contributions", summary_id="headcount", run_id="count-run", group_index=0
    )
    group = await execute_tool(lab.scope, call)
    measure = await execute_tool(lab.scope, call.model_copy(update={"measure": "total_age"}))
    assert isinstance(group.data, dict) and group.data["total"] == 3
    assert isinstance(measure.data, dict) and measure.data["total"] == 1
    refs = [r for r in measure.references if isinstance(r, SourceReference)]
    assert {(r.dataset_id, r.quote) for r in refs} == {
        ("joined-people", "101,One,001\n"),
        ("people", "001,Ada,31\n"),
    }
    values = [r for r in measure.references if isinstance(r, SummaryReference)]
    assert [(r.value, r.missing_count, r.null_count) for r in values] == [("31", 2, 0)]


@pytest.mark.parametrize("branch", ["source", "reference_source"])
@pytest.mark.parametrize(
    "fault", ["locator", "quote", "row_number", "revision_id", "source_sha256"]
)
async def test_rehashed_source_tampering_rejected_through_original(
    analytical_lab: AnalyticalLab,
    branch: str,
    fault: str,
) -> None:
    lab = install_archive(analytical_lab, joined_archive(analytical_lab))
    run = lab.archive.summary_runs[0].run
    source = run.source_rows[0]
    citation = source.source if branch == "source" else source.reference_source
    assert citation is not None
    forged = citation.model_copy(update={fault: 2 if fault == "row_number" else "forged"})
    source = source.model_copy(update={branch: forged})
    sources = (source, *run.source_rows[1:])
    run = run.model_copy(
        update={
            "source_rows": sources,
            "source_lineage_sha256": canonical_sha256([r.model_dump(mode="json") for r in sources]),
        }
    )
    stored = lab.database.get(SummaryRunRow, run.id)
    assert stored is not None
    stored.payload_json, stored.publication_sha256 = run.model_dump_json(), publication_sha256(run)
    result = await execute_tool(
        lab.scope,
        AnalyticalToolCall(
            tool="contributions",
            summary_id=run.summary_id,
            run_id=run.id,
            group_index=0,
            measure="total_age",
        ),
    )
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
    assert not result.references


@pytest.mark.parametrize("reverse", [False, True])
async def test_compare_public_entry_point_preserves_input_order(
    analytical_lab: AnalyticalLab,
    reverse: bool,
) -> None:
    initial = analytical_lab.archive.summary_runs[0].run
    later = initial.model_copy(
        update={
            "id": "later",
            "job_id": "later",
            "request_id": uuid4(),
            "input_revision_id": "revision-2",
            "publication_id": "later",
            "applied_version": 5,
        }
    )
    archive = ready_history(
        analytical_lab.archive.model_copy(
            update={
                "summary_runs": [BackupSummaryRun(run=later)],
            }
        )
    )
    later = archive.summary_runs[0].run.model_copy(update={"status": "published"})
    analytical_lab.database.add(
        SummaryRunRow(
            id=later.id,
            summary_id=later.summary_id,
            request_id=str(later.request_id),
            payload_json=later.model_dump_json(),
            publication_sha256=publication_sha256(later),
        )
    )
    analytical_lab.database.commit()
    first_id, second_id = (later.id, initial.id) if reverse else (initial.id, later.id)
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="compare_summaries",
            summary_id="headcount",
            run_id=first_id,
            other_run_id=second_id,
        ),
    )
    assert isinstance(result.data, dict) and result.data["total"] == 1
    comparisons = [r for r in result.references if r.kind == "comparison"]
    assert [
        (r.earlier_run_id, r.later_run_id, r.earlier, r.later, r.difference) for r in comparisons
    ] == [
        (first_id, second_id, "31", "70", "39")
        if reverse
        else (first_id, second_id, "70", "31", "-39")
    ]
    assert result.data["context"] == {
        "summary_id": "headcount",
        "earlier_run_id": first_id,
        "later_run_id": second_id,
    }
