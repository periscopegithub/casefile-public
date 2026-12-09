from sqlalchemy import CheckConstraint, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class PluginSwitchRow(Base):
    __tablename__ = "assistant_plugin_switches"
    __table_args__ = (CheckConstraint("revision >= 0"),)
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    overrides_json: Mapped[str] = mapped_column(Text)
