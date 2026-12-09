import re
from typing import Final

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.schemas import Evidence, Workspace

READABLE: Final = "(CAST(:everything AS boolean) OR data_source_id = ANY(:readable))"
MATCH: Final = "to_tsvector('english', content) @@ websearch_to_tsquery('english', :query)"
RANK: Final = "ts_rank(to_tsvector('english', content), websearch_to_tsquery('english', :query))"
SEARCH_WHERE: Final = f"{READABLE} AND {MATCH}"
SEARCH_SQL: Final = (
    f"SELECT payload_json FROM evidence WHERE {SEARCH_WHERE} ORDER BY {RANK} DESC, id LIMIT 12"  # noqa: S608 - constant fragments
)
TITLE: Final = "lower(CAST(payload_json AS jsonb)->>'title')"
TITLE_HIT: Final = f"strpos({TITLE}, lower(:query)) > 0"
PAGE_WHERE: Final = f"{READABLE} AND ({MATCH} OR {TITLE_HIT})"
PAGE_ORDER: Final = f"{TITLE_HIT} DESC, {RANK} DESC, id"


def readable_parameters(readable: frozenset[str] | None) -> dict[str, object]:
    return {"everything": readable is None, "readable": sorted(readable or ())}


async def search(
    session: AsyncSession, query: str, readable: frozenset[str] | None = None
) -> list[Evidence]:
    """Full-text search; with `readable`, only evidence whose data source the reader reads."""
    rows = await session.execute(
        text(SEARCH_SQL).bindparams(bindparam("readable", type_=ARRAY(Text))),
        {"query": query, **readable_parameters(readable)},
    )
    return [Evidence.model_validate_json(row[0]) for row in rows]


async def evidence_page(
    session: AsyncSession, query: str, readable: frozenset[str] | None, *, offset: int, limit: int
) -> tuple[list[Evidence], int]:
    """One page of readable evidence: newest first, or, with a query, title matches first and then
    by full-text rank on the content (A24)."""
    if query:
        where = PAGE_WHERE
        order = PAGE_ORDER
        parameters: dict[str, object] = {"query": query, **readable_parameters(readable)}
    else:
        where = READABLE
        order = "CAST(payload_json AS jsonb)->>'occurred_at' DESC, id"
        parameters = readable_parameters(readable)
    # Only the constant fragments above are joined; every value is a bound parameter.
    page_sql = f"SELECT payload_json FROM evidence WHERE {where} ORDER BY {order}"  # noqa: S608 - constant fragments
    count_sql = f"SELECT count(*) FROM evidence WHERE {where}"  # noqa: S608 - constant fragments
    readable_type = bindparam("readable", type_=ARRAY(Text))
    rows = await session.execute(
        text(f"{page_sql} LIMIT :limit OFFSET :offset").bindparams(readable_type),
        {**parameters, "limit": limit, "offset": offset},
    )
    total = await session.scalar(text(count_sql).bindparams(readable_type), parameters)
    return [Evidence.model_validate_json(row[0]) for row in rows], total or 0


def select_evidence(workspace: Workspace, question: str) -> list[Evidence]:
    stopwords = {
        "the",
        "and",
        "what",
        "which",
        "show",
        "with",
        "this",
        "that",
        "from",
        "have",
        "does",
        "were",
        "case",
        "evidence",
        "about",
        "these",
    }
    terms = set(re.findall(r"[a-z0-9-]{3,}", question.lower())) - stopwords
    scored = [
        (len(terms & set(re.findall(r"[a-z0-9-]+", e.content.lower()))), e)
        for e in workspace.evidence
    ]
    return [e for score, e in sorted(scored, key=lambda pair: (-pair[0], pair[1].id)) if score > 0][
        :12
    ]
