from harbor import summary_sources


def test_csv_quotes_preserve_multiline_and_original_spacing() -> None:
    raw = b'id,name\r\nA,"one\r\ntwo"\r\nB, three \r\n'
    result = summary_sources.row_quotes(raw, "csv")
    assert result == {1: 'A,"one\r\ntwo"\r\n', 2: "B, three \r\n"}


def test_json_quotes_preserve_original_substrings() -> None:
    raw = b'[ { "id" : "A", "nested": {"x":[1,2]} },\n{"id":"B"} ]'
    result = summary_sources.row_quotes(raw, "json")
    assert result == {1: '{ "id" : "A", "nested": {"x":[1,2]} }', 2: '{"id":"B"}'}
    assert all(value in raw.decode() for value in result.values())


def test_csv_unicode_separators_are_content_not_physical_rows() -> None:
    text = 'id,name\nA,"one\u2028two"\nB,three\n'
    assert summary_sources.row_quotes(text.encode(), "csv") == {
        1: 'A,"one\u2028two"\n',
        2: "B,three\n",
    }


def test_quote_limit_is_an_exact_prefix() -> None:
    raw = ('[{"value":"' + "a" * 1800 + '"}]').encode()
    result = summary_sources.row_quotes(raw, "json")
    assert len(result[1]) == 1500
    assert result[1] in raw.decode()
