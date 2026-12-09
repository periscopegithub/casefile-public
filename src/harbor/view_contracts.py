"""The co-pilot's view context (D12): what the asker's screen shows, as the client sends it.

Imports only `typing` and `pydantic`: `analytical_contracts` imports this module.
"""

from typing import Annotated, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

NO_NUL: Final = r"^[^\x00]*$"
MAX_VIEW_BYTES: Final = 16384

ViewKind = Literal[
    "dashboard",
    "entities.list",
    "entities.detail",
    "entities.compare",
    "graph",
    "review",
    "sources",
    "sources.detail",
    "data",
    "insights",
    "hypotheses",
    "automation",
    "schema",
    "admin.org",
    "admin.users",
    "admin.team",
    "settings.ai",
]
VIEW_KINDS: Final[tuple[ViewKind, ...]] = get_args(ViewKind)
Id = Annotated[str, Field(min_length=1, max_length=80, pattern=NO_NUL)]


class ViewContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GraphHighlight(ViewContract):
    kind: Literal["path", "expansion", "seed"]
    ids: tuple[Id, ...] = Field(default=(), max_length=20)


class GraphView(ViewContract):
    node_ids: tuple[Id, ...] = Field(default=(), max_length=150)
    link_ids: tuple[Id, ...] = Field(default=(), max_length=300)
    hidden_type_ids: tuple[Id, ...] = Field(default=(), max_length=20)
    hidden_link_type_ids: tuple[Id, ...] = Field(default=(), max_length=40)
    highlight: GraphHighlight | None = None


class ViewContext(ViewContract):
    view: ViewKind
    title: str = Field(default="", max_length=120, pattern=NO_NUL)
    route: str = Field(default="", max_length=300, pattern=NO_NUL)
    type_id: Id | None = None
    query: str = Field(default="", max_length=200, pattern=NO_NUL)
    sort: str | None = Field(default=None, min_length=1, max_length=80, pattern=NO_NUL)
    order: Literal["asc", "desc"] | None = None
    page: int = Field(default=1, ge=1, le=10000)
    object_ids: tuple[Id, ...] = Field(default=(), max_length=50)
    focus_id: Id | None = None
    selection_ids: tuple[Id, ...] = Field(default=(), max_length=10)
    graph: GraphView | None = None


class AskedFrom(ViewContract):
    view: ViewKind
    title: str = Field(max_length=120)
    object_count: int = Field(ge=0)


class Suggestion(ViewContract):
    label: str = Field(min_length=1, max_length=80)
    action: str
    params: dict[str, str | list[str]]


class SuggestionRequest(ViewContract):
    view: ViewContext


class SuggestionList(ViewContract):
    items: list[Suggestion] = Field(max_length=4)
