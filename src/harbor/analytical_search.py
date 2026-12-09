import math
import re
from collections.abc import Sequence
from typing import Final

from harbor.schemas import Evidence

STOPWORDS: Final = frozenset(
    {
        "about",
        "all",
        "and",
        "any",
        "are",
        "been",
        "but",
        "can",
        "case",
        "could",
        "did",
        "does",
        "evidence",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "into",
        "its",
        "not",
        "show",
        "should",
        "that",
        "the",
        "their",
        "there",
        "these",
        "they",
        "this",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
    }
)


def fold(token: str) -> str:
    if len(token) >= 5 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) >= 5 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def terms(text: str) -> frozenset[str]:
    return frozenset(
        fold(token)
        for token in re.findall(r"[a-z0-9-]{3,}", text.casefold())
        if token not in STOPWORDS
    )


def ranked(evidence: Sequence[Evidence], query: str) -> list[tuple[Evidence, tuple[str, ...]]]:
    ordered = sorted(evidence, key=lambda item: item.id)
    wanted = terms(query)
    if not wanted:
        needle = query.casefold()
        return [
            (item, ())
            for item in ordered
            if needle in item.content.casefold() or needle in item.title.casefold()
        ]
    matches = [(item, wanted & terms(f"{item.id} {item.title} {item.content}")) for item in ordered]
    frequency = {term: sum(term in found for _, found in matches) for term in wanted}
    weight = {
        term: math.log((len(ordered) + 1) / (count + 1)) + 1 for term, count in frequency.items()
    }
    scored = [
        (
            -sum(weight[term] for term in sorted(found)),
            -len(found),
            item.id,
            item,
            tuple(sorted(found)),
        )
        for item, found in matches
        if found
    ]
    return [(item, found) for *_, item, found in sorted(scored, key=lambda row: row[:3])]
