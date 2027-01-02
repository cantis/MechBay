from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import Base


class MulCardStats(Base):
    """Alpha Strike card stats for one variant, pasted once from its MUL page.

    Kept separate from ``mul_units`` so re-importing the data file never discards them.
    """

    __tablename__ = 'mul_card_stats'

    unit_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    stats_json: Mapped[str] = mapped_column(Text, nullable=False)
    saved_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(UTC))
