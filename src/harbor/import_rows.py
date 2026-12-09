from sqlalchemy import ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class ImportBatchRow(Base):
    __tablename__ = "import_batches"
    __table_args__ = (UniqueConstraint("source_sha256", "mapping_version", "expected_version"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64))
    mapping_version: Mapped[str] = mapped_column(String(80))
    expected_version: Mapped[int] = mapped_column(Integer)
    payload_json: Mapped[str] = mapped_column(Text)
    source_json: Mapped[str] = mapped_column(Text)
    applied_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    applied_version: Mapped[int | None] = mapped_column(Integer)


class ExternalIdentityRow(Base):
    __tablename__ = "external_identities"
    __table_args__ = (
        ForeignKeyConstraint(["object_id"], ["ontology_objects.id"]),
        ForeignKeyConstraint(["batch_id"], ["import_batches.id"]),
    )
    dataset: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_type: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(80))
    batch_id: Mapped[str] = mapped_column(String(80))
    locator: Mapped[str] = mapped_column(Text)
