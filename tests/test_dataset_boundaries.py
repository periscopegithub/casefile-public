from uuid import uuid4

import httpx
import pytest
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    finish_preview,
    workspace,
)

from harbor.config import Settings
from harbor.dataset_contracts import DatasetUpload
from harbor.dataset_parser import MAX_BYTES, DatasetError, parse_upload

pytest_plugins = ["test_dataset_support"]


@pytest.mark.parametrize(
    "raw,format",
    [
        (b"id\n" + b"x\n" * 1001, "csv"),
        (b'[{"id":"x"}]' + b" " * MAX_BYTES, "json"),
        (
            (
                ",".join(f"f{i}" for i in range(101)) + "\n" + ",".join("x" for _ in range(101))
            ).encode(),
            "csv",
        ),
        (b'id,name\n1,"unterminated', "csv"),
        (b"\xff", "csv"),
    ],
)
def test_parser_rejects_limits_and_malformed_data(raw: bytes, format: str) -> None:
    with pytest.raises(DatasetError):
        parse_upload(raw, "json" if format == "json" else "csv")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "filename,media,raw,status",
    [
        ("people.csv", "text/csv", b"\xff", 422),
        ("people.csv", "text/csv", b"x" * (MAX_BYTES + 1), 413),
        ("people.zip", "application/zip", b"PK", 415),
        ("run.sh", "text/plain", b"echo hello", 415),
        ("../people.csv", "text/csv", b"id\n001", 422),
        ("https://example.invalid/data.csv", "text/csv", b"id\n001", 422),
        ("people.json", "application/json", b'[{"id":NaN}]', 422),
        ("people.json", "application/json", b'[{"id":"\\ud800"}]', 422),
    ],
)
async def test_upload_boundary_is_atomic(
    client: httpx.AsyncClient, dataset_lab: None, filename: str, media: str, raw: bytes, status: int
) -> None:
    fixture = await create_people(client)
    before = (await client.get(f"{PREFIX}/{fixture.dataset.id}/uploads")).json()
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.id}/uploads",
        params={"filename": filename},
        headers={"Content-Type": media},
        content=raw,
    )
    assert response.status_code == status, response.text
    assert (await client.get(f"{PREFIX}/{fixture.dataset.id}/uploads")).json() == before
    assert (await workspace(client)).evidence == []


@pytest.mark.anyio
async def test_unknown_property_mapping_rejected_without_new_version(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    url = f"{PREFIX}/{fixture.dataset.id}/mappings"
    response = await client.post(
        url,
        json={
            "request_id": str(uuid4()),
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"country": "not_defined"},
        },
    )
    assert response.status_code == 422
    assert len((await client.get(url)).json()) == 1


@pytest.mark.anyio
async def test_omitted_property_and_explicit_null_have_distinct_revision_history(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    for raw, present in [
        (b'[{"id":"001","name":"Ada","country":null}]', True),
        (b'[{"id":"001","name":"Ada"}]', False),
    ]:
        response = await client.post(
            f"{PREFIX}/{fixture.dataset.id}/uploads?filename=people.json",
            headers={"Content-Type": "application/json"},
            content=raw,
        )
        assert response.status_code == 201
        upload = DatasetUpload.model_validate(response.json())
        preview = await finish_preview(
            client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
        )
        assert preview.status == "ready"
        field = next(c for c in preview.changes[0].fields if c.field == "country")
        assert field.before_present and field.after_present == present and field.after is None
        await approve(client, preview)
    value = await workspace(client)
    assert value.ontology and len(value.ontology.objects) == 2
    assert len(value.ontology.assertions) == 5
    assert {(a.property_name, a.value) for a in value.ontology.assertions} == {
        ("country", "GB"),
        ("country", "US"),
        ("country", None),
        ("name", "Ada"),
        ("name", "Bea"),
    }
    assert {o.name: o.properties for o in value.ontology.objects} == {
        "Ada": {"country": None},
        "Bea": {"country": "US"},
    }


def test_large_csv_field_within_file_limit_and_multiline_content_are_preserved() -> None:
    raw = b'id,note\r\n001,"hello\r\nworld"\r\n002,' + b"x" * 131073
    parsed = parse_upload(raw, "csv")
    assert parsed.rows[0].values["note"] == "hello\r\nworld"
    assert len(str(parsed.rows[1].values["note"])) == 131073
