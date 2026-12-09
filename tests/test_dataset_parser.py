import pytest


def test_csv_preserves_identifier_strings() -> None:
    # Given a numeric-looking identifier in UTF-8 CSV.
    from harbor import dataset_parser

    raw = b"id,name\n001,Ada\n"
    # When parsing the upload.
    parsed = dataset_parser.parse_upload(raw, "csv")
    # Then identifiers remain strings.
    assert parsed.rows[0].values == {"id": "001", "name": "Ada"}


def test_json_preserves_missing_and_null() -> None:
    # Given two records with different field presence.
    from harbor import dataset_parser

    # When parsing JSON.
    parsed = dataset_parser.parse_upload(b'[{"id":"1","value":null},{"id":"2"}]', "json")
    # Then null is not confused with an absent field.
    assert parsed.rows[0].values["value"] is None
    assert "value" not in parsed.rows[1].values


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b"{}",
        b'[{"id":1,"id":2}]',
        b'[{"id":NaN}]',
        b'[{"id":"1","x":1e400}]',
        b'[{"id":"\\ud800"}]',
        b'[{"id":"\\u0000"}]',
        b'[{"id":' + b"1" * 5000 + b"}]",
    ],
)
def test_json_rejects_invalid_dataset(raw: bytes) -> None:
    # Given an invalid dataset document.
    from harbor import dataset_parser

    # When parsing it, then the typed boundary rejects it.
    with pytest.raises(dataset_parser.DatasetError):
        dataset_parser.parse_upload(raw, "json")
