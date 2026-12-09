from pydantic import JsonValue
from sqlalchemy import Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base
from harbor.graph_contracts import GraphView, GraphViewState


class GraphViewRow(Base):
    __tablename__ = "graph_views"
    user_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


def view_contract(row: GraphViewRow) -> GraphView:
    return GraphView(
        id=row.id,
        name=row.name,
        version=row.version,
        state=GraphViewState.model_validate(row.payload),
    )
