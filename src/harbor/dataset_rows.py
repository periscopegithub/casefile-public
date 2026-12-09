from sqlalchemy import (
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class DatasetRow(Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("request_id"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class DatasetUploadRow(Base):
    __tablename__ = "dataset_uploads"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_id"], ["datasets.id"]),
        ForeignKeyConstraint(["data_source_id"], ["data_sources.id"]),
        UniqueConstraint("dataset_id", "source_sha256", "data_source_id"),
        Index("dataset_uploads_source", "data_source_id"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(80))
    source_sha256: Mapped[str] = mapped_column(String(64))
    payload_json: Mapped[str] = mapped_column(Text)
    data_source_id: Mapped[str] = mapped_column(String(100))


class DatasetMappingRow(Base):
    __tablename__ = "dataset_mappings"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_id"], ["datasets.id"]),
        UniqueConstraint("dataset_id", "request_id"),
    )
    dataset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class DatasetRevisionRow(Base):
    __tablename__ = "dataset_revisions"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_id"], ["datasets.id"]),
        ForeignKeyConstraint(["upload_id"], ["dataset_uploads.id"]),
        ForeignKeyConstraint(
            ["dataset_id", "mapping_version"],
            ["dataset_mappings.dataset_id", "dataset_mappings.version"],
        ),
        UniqueConstraint("dataset_id", "request_id"),
        UniqueConstraint("dataset_id", "number"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(80))
    upload_id: Mapped[str] = mapped_column(String(80))
    mapping_version: Mapped[int] = mapped_column(Integer)
    number: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)
    preview_json: Mapped[str] = mapped_column(Text, default="{}")


class DatasetIdentityRow(Base):
    __tablename__ = "dataset_identities"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_id"], ["datasets.id"]),
        ForeignKeyConstraint(["revision_id"], ["dataset_revisions.id"]),
        UniqueConstraint("record_id"),
    )
    dataset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(500), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(80))
    revision_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)
