from pydantic import JsonValue
from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class SavedObjectSetRow(Base):
    __tablename__ = "saved_object_sets"
    __table_args__ = (UniqueConstraint("user_id", "name", name="saved_object_sets_name"),)
    user_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
