"""Move an existing SQLite database from the retired MUL's ids to the new MUL's.

Unit ids became text, and faction, era and unit type numbers were reassigned, so stored
numbers are recalculated from the names saved next to them. Safe to run on every start.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import structlog
from sqlalchemy import text

from .services import mul_service

logger = structlog.get_logger()

UNIT_ID_TABLES = (
    "alpha_strike_assignments",
    "campaign_units",
    "sortie_units",
    "unit_configuration_events",
)
# table -> (faction id, faction name, era id, era name) columns
_FILTER_TABLES = {
    "alpha_strike_forces": ("mul_faction_id", "faction_name", "mul_era_id", "era_name"),
    "campaigns": ("mul_faction_id", "mul_faction_name", "mul_era_id", "mul_era_name"),
}


def tables_with_numeric_unit_ids(conn, tables: set[str]) -> list[str]:
    found = []
    for table in UNIT_ID_TABLES:
        if table not in tables:
            continue
        columns = conn.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
        if any(row[1] == "mul_unit_id" and "INT" in row[2].upper() for row in columns):
            found.append(table)
    return found


def backup_database(database: str | None) -> Path | None:
    """Copy a file database next to itself before tables are rebuilt."""
    if not database or not Path(database).is_file():
        return None
    target = Path(f"{database}.pre-mul-{datetime.now():%Y%m%d_%H%M%S}.bak")
    source = sqlite3.connect(database)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    logger.info("database_backed_up", path=str(target))
    return target


def remap_saved_ids(conn, tables: set[str]) -> None:
    """Recalculate faction, era and unit type ids from their saved names.

    A name the new MUL no longer has gets id 0, so it can never match another entry.
    """
    lists = {"faction": mul_service.get_factions(), "era": mul_service.get_eras()}
    for table, (faction_id, faction_name, era_id, era_name) in _FILTER_TABLES.items():
        if table not in tables:
            continue
        for kind, id_column, name_column in (
            ("faction", faction_id, faction_name),
            ("era", era_id, era_name),
        ):
            names = conn.execute(
                text(f"SELECT DISTINCT {name_column} FROM {table} WHERE {name_column} != ''")
            ).fetchall()
            for (name,) in names:
                entry = mul_service.find_by_name(lists[kind], name)
                conn.execute(
                    text(
                        f"UPDATE {table} SET {id_column} = :new_id, {name_column} = :new_name "
                        f"WHERE {name_column} = :name"
                    ),
                    {
                        "new_id": entry["id"] if entry else 0,
                        "new_name": entry["name"] if entry else name,
                        "name": name,
                    },
                )

    for table in UNIT_ID_TABLES[:3]:
        if table not in tables:
            continue
        names = conn.execute(
            text(f"SELECT DISTINCT unit_type_name FROM {table} WHERE unit_type_name != ''")
        ).fetchall()
        for (name,) in names:
            type_id = mul_service.map_miniature_type_to_mul(name)
            if type_id is not None:
                conn.execute(
                    text(f"UPDATE {table} SET unit_type_id = :type_id WHERE unit_type_name = :n"),
                    {"type_id": type_id, "n": name},
                )
    conn.commit()
