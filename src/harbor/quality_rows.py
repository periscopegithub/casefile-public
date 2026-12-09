from sqlalchemy import ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class QualityPolicyRow(Base):
    __tablename__ = "quality_policies"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_id"], ["datasets.id"]),
        UniqueConstraint("dataset_id", "request_id"),
    )
    dataset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload_json: Mapped[str] = mapped_column(Text)


class QualityPolicyStateRow(Base):
    __tablename__ = "quality_policy_states"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "active_version"],
            ["quality_policies.dataset_id", "quality_policies.version"],
        ),
    )
    dataset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    active_version: Mapped[int] = mapped_column(Integer)


class QualityPolicyActivationRow(Base):
    __tablename__ = "quality_policy_activations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "version"],
            ["quality_policies.dataset_id", "quality_policies.version"],
        ),
    )
    dataset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    payload_json: Mapped[str] = mapped_column(Text)
