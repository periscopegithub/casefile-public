from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class AnalyticalTraceRow(Base):
    __tablename__ = "analytical_traces"
    run_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[str] = mapped_column(Text)
