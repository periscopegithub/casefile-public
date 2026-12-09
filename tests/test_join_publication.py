from dataclasses import replace
from uuid import uuid4

from test_e6_samples import people_context as people_context
from test_join_engine import join, reference
from test_pipeline_engine import upload, version

from harbor.dataset_apply import apply_preview
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_preview import PreviewContext, build_preview
from harbor.pipeline_contracts import PipelineRef, TrimStep
from harbor.pipeline_lineage import TransformationLineage
from harbor.schemas import Workspace, WorkspaceMeta


def test_publication_links_derived_property_to_both_original_rows(
    people_context: PreviewContext,
) -> None:
    parsed = upload([{"source_id": "A", "display_name": "Account A", "bank_id": "001"}])
    ref = reference()
    plan = version([join(), TrimStep(op="trim", field="institution", output="clean")]).model_copy(
        update={"engine_version": "2"}
    )
    context = replace(
        people_context,
        dataset=people_context.dataset.model_copy(update={"type_id": "account"}),
        mapping=people_context.mapping.model_copy(
            update={"properties": {"clean": "institution"}, "ignored_fields": []}
        ),
        pipeline=plan,
        reference=ref,
    )
    preview = build_preview(context, parsed)
    assert preview.errors == []
    revision = DatasetRevision(
        id="joined-revision",
        dataset_id=context.dataset.id,
        job_id="job",
        upload_id=context.upload.id,
        mapping_version=1,
        expected_version=1,
        request_id=uuid4(),
        number=1,
        status="ready",
        source_sha256=context.upload.source_sha256,
        created_by="investigator",
        created_at="2026-09-25",
        engine_version="2",
        pipeline=PipelineRef(pipeline_id=plan.pipeline_id, version=plan.version),
        reference_manifest=ref.manifest,
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Lab", description="Synthetic"),
        evidence=[],
        hypotheses=[],
        ontology=context.ontology,
    )
    result, identities = apply_preview(workspace, context, revision, parsed, preview)
    assert result.ontology is not None
    assertion = result.ontology.assertions[-1]
    assert assertion.value == "Bank A"
    lineage = TransformationLineage.model_validate(assertion.metadata["transformation"])
    assert lineage.join is not None
    assert lineage.join.reference_fields == ["name"]
    assert lineage.join.reference.revision_id == "v1"
    sources = {e.id: e for e in result.evidence}
    for citation in (assertion.source, lineage.raw_source, lineage.join.raw_source):
        assert citation is not None
        assert citation.quote in sources[citation.evidence_id].content
        assert citation.locator == sources[citation.evidence_id].locator
    assert sources[lineage.join.raw_source.evidence_id].file_sha256 == ref.manifest.source_sha256
    assert " Bank A " in sources[lineage.join.raw_source.evidence_id].content
    repeated = build_preview(
        replace(context, ontology=result.ontology, identities=identities), parsed
    )
    again, _ = apply_preview(
        result, replace(context, ontology=result.ontology), revision, parsed, repeated
    )
    assert again.evidence == result.evidence
    assert again.ontology == result.ontology


def test_joined_json_string_is_not_reparsed_as_csv_json(people_context: PreviewContext) -> None:
    parsed = upload([{"source_id": "A", "display_name": "Account A", "bank_id": "001"}])
    ref = reference()
    ref = ref.model_copy(
        update={"rows": [ref.rows[0].model_copy(update={"values": {"name": '{"count": 0}'}})]}
    )
    plan = version([join()]).model_copy(update={"engine_version": "2"})
    context = replace(
        people_context,
        reference=ref,
        pipeline=plan,
        mapping=people_context.mapping.model_copy(
            update={"properties": {"institution": "properties"}, "ignored_fields": []}
        ),
    )
    preview = build_preview(context, parsed)
    assert preview.counts["errors"] == 1
    assert preview.records == []
