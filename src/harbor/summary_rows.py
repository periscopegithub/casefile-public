from sqlalchemy import Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class SummaryRow(Base):
    __tablename__ = "summaries"
    __table_args__ = (UniqueConstraint("request_id"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class SummaryVersionRow(Base):
    __tablename__ = "summary_versions"
    __table_args__ = (UniqueConstraint("request_id"),)
    summary_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class SummaryRunRow(Base):
    __tablename__ = "summary_runs"
    __table_args__ = (
        UniqueConstraint("request_id"),
        UniqueConstraint("decision_request_id"),
        UniqueConstraint("publication_sha256"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    summary_id: Mapped[str] = mapped_column(String(80), index=True)
    request_id: Mapped[str] = mapped_column(String(80))
    decision_request_id: Mapped[str | None] = mapped_column(String(80))
    publication_sha256: Mapped[str | None] = mapped_column(String(64))
    payload_json: Mapped[str] = mapped_column(Text)
