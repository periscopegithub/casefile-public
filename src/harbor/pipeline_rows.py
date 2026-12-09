from sqlalchemy import ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class PipelineRow(Base):
    __tablename__ = "pipelines"
    __table_args__ = (UniqueConstraint("request_id"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class PipelineVersionRow(Base):
    __tablename__ = "pipeline_versions"
    __table_args__ = (
        ForeignKeyConstraint(["pipeline_id"], ["pipelines.id"]),
        UniqueConstraint("pipeline_id", "request_id"),
    )
    pipeline_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)
