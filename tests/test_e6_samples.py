from pathlib import Path
from uuid import uuid4

import pytest

from harbor.dataset_contracts import Dataset, DatasetIdentity, DatasetUpload, MappingVersion
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview
from harbor.ontograph_seed import build_seed
from harbor.ontograph_seed_source import bundled_snapshot
from harbor.ontology_contracts import OntologySnapshot

SAMPLES = Path(__file__).resolve().parent / "fixtures" / "labs" / "import-lab"


@pytest.fixture
def people_context() -> PreviewContext:
    ontology = build_seed(bundled_snapshot()).workspace.ontology
    assert isinstance(ontology, OntologySnapshot)
    dataset = Dataset(
        id="people",
        name="Lab people",
        kind="object",
        type_id="person",
        request_id=uuid4(),
        created_by="reviewer",
        created_at="2026-09-22",
    )
    upload = DatasetUpload(
        id="upload",
        dataset_id="people",
        filename="people-v1.csv",
        format="csv",
        source_sha256="a" * 64,
        size_bytes=100,
        row_count=3,
        fields=[],
        sample_rows=[],
        created_by="reviewer",
        created_at="2026-09-22",
    )
    mapping = MappingVersion(
        dataset_id="people",
        version=1,
        request_id=uuid4(),
        created_by="reviewer",
        created_at="2026-09-22",
        source_id_field="source_id",
        display_name_field="display_name",
        properties={"nationality": "nationality", "metadata": "properties"},
        ignored_fields=["operator_note"],
    )
    return PreviewContext(
        dataset=dataset, upload=upload, mapping=mapping, ontology=ontology, identities=[]
    )


def test_people_sample_preserves_identifiers_and_nested_values(people_context: PreviewContext):
    # Given the bundled CSV and a saved mapping into Jade's existing person type.
    parsed = parse_upload((SAMPLES / "people-v1.csv").read_bytes(), "csv")
    # When the generic preview processes it.
    preview = build_preview(people_context, parsed)
    # Then no bespoke code or value inference is necessary.
    assert not preview.errors
    assert [r.source_id for r in preview.records] == ["001", "002", "003"]
    assert preview.records[0].properties["properties"] == {
        "clearance": {"active": False, "checks": 0},
        "aliases": [],
        "remark": "",
    }
    assert preview.records[2].properties["properties"] is None


def test_second_sample_shows_reviewable_changes_and_missing_rows(people_context: PreviewContext):
    # Given approved first-revision identities and the same mapping recipe.
    first = build_preview(
        people_context, parse_upload((SAMPLES / "people-v1.csv").read_bytes(), "csv")
    )
    identities = [
        DatasetIdentity(
            dataset_id="people",
            source_id=r.source_id,
            record_id=f"object-{r.source_id}",
            revision_id="revision-1",
            record=r,
        )
        for r in first.records
    ]
    context = PreviewContext(
        dataset=people_context.dataset,
        upload=people_context.upload,
        mapping=people_context.mapping,
        ontology=people_context.ontology,
        identities=identities,
    )
    # When the changed file is previewed.
    preview = build_preview(context, parse_upload((SAMPLES / "people-v2.csv").read_bytes(), "csv"))
    # Then changes are explicit and the missing row is not a deletion instruction.
    assert preview.counts == {"new": 1, "unchanged": 1, "changed": 1, "missing": 1, "errors": 0}
    assert next(c for c in preview.changes if c.source_id == "003").status == "missing"
    assert next(c for c in preview.changes if c.source_id == "001").fields[0].field == "nationality"


def test_organization_sample_preserves_json_null_and_registration_strings():
    # Given the bundled organization JSON.
    raw = (SAMPLES / "organizations.json").read_bytes()
    # When it crosses the generic parser boundary.
    parsed = parse_upload(raw, "json")
    # Then exact identifier strings and explicit null survive.
    assert parsed.rows[0].values["registration_number"] == "000817"
    assert parsed.rows[1].values["metadata"] is None


def test_employment_sample_preserves_directed_endpoint_columns():
    # Given the relationship sample.
    raw = (SAMPLES / "employment.csv").read_bytes()
    # When it crosses the CSV parser boundary.
    parsed = parse_upload(raw, "csv")
    # Then source and target identities retain their separate meaning.
    assert parsed.rows[0].values["person_id"] == "001"
    assert parsed.rows[0].values["organization_id"] == "ORG-01"
