from collections.abc import AsyncIterator
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.view_context import ResolvedView, require_size, resolve
from harbor.view_contracts import Suggestion, SuggestionList, SuggestionRequest

MAX_CHIPS: Final = 4
MAX_LABEL: Final = 80
MAX_QUESTION: Final = 300
UNNAMED: Final = "this entity"

# Wording ported from Ontograph quick-ask-templates.ts.
ENTITY_TEMPLATES: Final[dict[str, tuple[str, str, str]]] = {
    "person": (
        "Show all connections for {name}",
        "Which organizations is {name} linked to?",
        "What transactions involve {name}?",
    ),
    "organization": (
        "Show all connections for {name}",
        "Who is linked to {name}?",
        "Which accounts belong to {name}?",
    ),
    "vehicle": (
        "Show all connections for {name}",
        "Who owns or has owned {name}?",
        "Which cases reference {name}?",
    ),
    "account": (
        "Show all connections for {name}",
        "Who holds {name}?",
        "Which transactions flow through {name}?",
    ),
    "case_record": (
        "Show all parties in {name}",
        "Which entities are linked to {name}?",
        "Which accounts are referenced by {name}?",
    ),
    "phone": (
        "Show all connections for {name}",
        "Who uses {name}?",
        "Which people are linked to {name}?",
    ),
    "address": (
        "Show all connections for {name}",
        "Who is associated with {name}?",
        "Which entities are registered at {name}?",
    ),
    "text": (
        "Show all connections for {name}",
        "Show all documents mentioning {name}",
        "Which cases reference {name}?",
    ),
}
PAGE_TEMPLATES: Final[dict[str, tuple[str, str, str]]] = {
    "dashboard": (
        "What entities exist?",
        "Show recent activity",
        "Summarize the most critical recent alerts",
    ),
    "graph": (
        "Identify key clusters in the visible network",
        "Find the central hub node",
        "Who has the most connections?",
    ),
    "data": (
        "What data has been ingested?",
        "Summarize the status of the latest sync",
        "Search for an entity",
    ),
    "entities": ("Search for an entity", "Show the most connected people", "Explore connections"),
    "": ("Search for an entity", "Explore connections", "Show graph overview"),
}


def cut(text: str, limit: int = MAX_LABEL) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def page_key(kind: str) -> str:
    if kind in ("dashboard", "graph", "data"):
        return kind
    return "entities" if kind.startswith("entities.") else ""


def action_chip(resolved: ResolvedView) -> Suggestion | None:
    view = resolved.view
    if view is None:
        return None
    names = {item.id: item.name or UNNAMED for item in resolved.objects}
    selected = list(view.selection_ids)
    subject = view.focus_id or (selected[0] if len(selected) == 1 else None)
    chip: Suggestion | None = None
    if view.view == "graph" and len(selected) >= 2:
        first, second = selected[0], selected[1]
        label = f"Find shortest path between {names[first]} and {names[second]}"
        params: dict[str, str | list[str]] = {"from_id": first, "to_id": second}
        chip = Suggestion(label=cut(label), action="graph_find_path", params=params)
    elif view.view.startswith("entities.") and len(selected) >= 2:
        params = {"object_ids": selected[:10]}
        chip = Suggestion(
            label="Compare the selected entities", action="open_compare", params=params
        )
    elif subject is not None and view.view == "graph":
        label = f"Expand {names[subject]} on the graph"
        chip = Suggestion(label=cut(label), action="graph_expand", params={"object_id": subject})
    elif subject is not None:
        label = f"Show {names[subject]} on the graph"
        chip = Suggestion(label=cut(label), action="open_graph", params={"object_ids": [subject]})
    if chip is None or chip.action not in resolved.available_actions:
        return None
    return chip


def build_suggestions(resolved: ResolvedView) -> list[Suggestion]:
    view = resolved.view
    if view is None:
        raise ValueError("suggestions need a view")
    found = {item.id: item for item in resolved.objects}
    selected = view.selection_ids
    subject = view.focus_id or (selected[0] if len(selected) == 1 else None)
    item = found.get(subject) if subject is not None else None
    if item is not None and item.type_id in ENTITY_TEMPLATES:
        name = item.name or UNNAMED
        texts = [text.replace("{name}", name) for text in ENTITY_TEMPLATES[item.type_id]]
    else:
        texts = list(PAGE_TEMPLATES[page_key(view.view)])
    chip = action_chip(resolved)
    asks = [
        Suggestion(label=cut(text), action="ask", params={"question": text[:MAX_QUESTION]})
        for text in texts
    ]
    chips = [chip, *asks] if chip is not None else asks
    return chips[:MAX_CHIPS]


def create_suggestions_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/assistant")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.post("/suggestions")
    async def suggestions(
        body: SuggestionRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> SuggestionList:
        require_size(body.view)
        resolved = await resolve(session, user, body.view)
        return SuggestionList(items=build_suggestions(resolved))

    return router
