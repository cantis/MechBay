from __future__ import annotations

from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..extensions import Base


class MulUnitRecord(Base):
    """One unit from the imported Master Unit List data file."""

    __tablename__ = "mul_units"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    chassis: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    search_name: Mapped[str] = mapped_column(String(256), nullable=False)
    type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    technology: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tonnage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    point_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    battle_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    intro_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    abilities: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    availability_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
