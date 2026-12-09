import pytest

from harbor.conversation_search import matching_snippet


@pytest.mark.parametrize(
    "text",
    [
        "needle " + "long context " * 100,
        "long context " * 100 + " needle",
        "long context " * 100 + " needle " + "more context " * 100,
        "文字" * 500 + " needle " + "文字" * 500,
        "a" * 1000 + "x" * 200 + "b" * 1000,
    ],
)
def test_snippets_include_the_entire_literal_match_within_the_character_limit(text: str) -> None:
    query = "x" * 200 if "x" * 200 in text else "needle"

    result = matching_snippet(text, query)

    assert result is not None
    assert query in result
    assert len(result) <= 240


@pytest.mark.parametrize(
    ("text", "query", "expected"),
    [
        ("Cargo AMBER arrived", "amber", "Cargo AMBER arrived"),
        ("The café is open", "CAFÉ", "The café is open"),
        ("文字", "文字", "文字"),
        ("literal 50%_complete", "%_", "literal 50%_complete"),
        ("ordinary words", "%", None),
        ("ordinary words", ".*", None),
        ("bounded title", "", "bounded title"),
    ],
)
def test_snippets_match_literal_text_without_interpreting_query_syntax(
    text: str, query: str, expected: str | None
) -> None:
    assert matching_snippet(text, query) == expected
