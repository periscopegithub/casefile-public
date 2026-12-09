from dataclasses import replace
from hashlib import sha256
from typing import Final

import pytest
from test_analytical_tools_support import AnalyticalLab

from harbor.analytical_contracts import AnalyticalToolCall, SourceReference
from harbor.analytical_tools import execute_tool
from harbor.dataset_contracts import DatasetUpload
from harbor.dataset_parser import parse_upload
from harbor.dataset_rows import DatasetRevisionRow, DatasetUploadRow
from harbor.summary_review import publication_sha256
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import canonical_sha256

pytestmark: Final = pytest.mark.anyio
pytest_plugins: Final = ["test_analytical_tools_support"]


@pytest.mark.parametrize("fault", ["raw_values", "locator", "aggregate"])
async def test_rehashed_payload_still_requires_verified_values(
    analytical_lab: AnalyticalLab,
    fault: str,
) -> None:
    run = analytical_lab.archive.summary_runs[0].run
    assert run.result is not None
    if fault == "aggregate":
        group = run.result.groups[0]
        measure = group.measures[0].model_copy(update={"value": "999"})
        result = run.result.model_copy(
            update={"groups": (group.model_copy(update={"measures": (measure,)}),)}
        )
        run = run.model_copy(update={"result": result})
    else:
        source = run.source_rows[0].model_copy(
            update={
                fault: {"age": "999"} if fault == "raw_values" else "forged",
            }
        )
        sources = (source, *run.source_rows[1:])
        run = run.model_copy(
            update={
                "source_rows": sources,
                "source_lineage_sha256": canonical_sha256(
                    [r.model_dump(mode="json") for r in sources]
                ),
            }
        )
    stored = analytical_lab.database.get(SummaryRunRow, run.id)
    assert stored is not None
    stored.payload_json, stored.publication_sha256 = run.model_dump_json(), publication_sha256(run)
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="contributions",
            summary_id=run.summary_id,
            run_id=run.id,
            group_index=0,
        ),
    )
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
    assert not result.references


@pytest.mark.parametrize("format", ["csv", "json"])
async def test_original_lexical_quotes_survive_source_verification(
    analytical_lab: AnalyticalLab,
    format: str,
) -> None:
    from harbor.analytical_references import source_reference

    raw = (
        b'id,name,age\r\n001,"Ada\r\nA",30\r\n'
        if format == "csv"
        else b'[\n { "id":"001", "name":"Ada\\nA", "age":30 }\n]'
    )
    run = analytical_lab.archive.summary_runs[0].run
    original = analytical_lab.archive.dataset_uploads[0]
    upload = DatasetUpload.model_validate(
        {
            **original.model_dump(),
            "format": format,
            "source_sha256": sha256(raw).hexdigest(),
            "size_bytes": len(raw),
        }
    )
    parsed = parse_upload(raw, upload.format)
    revision = analytical_lab.archive.dataset_revisions[0].revision.model_copy(
        update={
            "source_sha256": upload.source_sha256,
        }
    )
    upload_row = analytical_lab.database.get(DatasetUploadRow, upload.id)
    revision_row = analytical_lab.database.get(DatasetRevisionRow, revision.id)
    assert upload_row is not None and revision_row is not None
    upload_row.payload_json, revision_row.payload_json = (
        upload.model_dump_json(),
        revision.model_dump_json(),
    )
    (analytical_lab.scope.settings.data_dir / "evidence" / upload.source_sha256).write_bytes(raw)
    quote = (
        '001,"Ada\r\nA",30\r\n' if format == "csv" else '{ "id":"001", "name":"Ada\\nA", "age":30 }'
    )
    citation = run.source_rows[0].source.model_copy(
        update={
            "source_sha256": upload.source_sha256,
            "locator": parsed.rows[0].locator,
            "quote": quote,
        }
    )
    reference = await source_reference(analytical_lab.scope, citation, parsed.rows[0].values)
    assert isinstance(reference, SourceReference) and reference.quote == quote


async def test_object_source_locator_tamper_is_unavailable(analytical_lab: AnalyticalLab) -> None:
    ontology = analytical_lab.scope.workspace.ontology
    assert ontology is not None
    record = ontology.objects[0]
    assert record.source is not None
    changed = record.model_copy(
        update={"source": record.source.model_copy(update={"locator": "wrong"})}
    )
    scope = replace(
        analytical_lab.scope,
        workspace=analytical_lab.scope.workspace.model_copy(
            update={
                "ontology": ontology.model_copy(update={"objects": [changed]}),
            }
        ),
    )
    result = await execute_tool(
        scope, AnalyticalToolCall(tool="inspect_object", object_id=record.id)
    )
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
