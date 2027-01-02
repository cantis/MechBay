"""Load the Master Unit List data file (``mul-data.json``) into the local database."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import delete

from ..extensions import session_scope
from ..models.mul_unit_record import MulUnitRecord
from . import mul_service

logger = structlog.get_logger()


@dataclass(frozen=True)
class ImportResult:
    units: int
    unknown_factions: list[str]


def import_bundle(content: str | bytes) -> ImportResult:
    """Replace the local unit list with the contents of a data file.

    Saved card stats live in their own table and are kept.
    """
    try:
        data = json.loads(content)
        names = {
            key: {row["id"]: row["name"] for row in data[key]}
            for key in ("unit_types", "roles", "technologies")
        }
        codes = {row["id"]: row["code"] for row in data["abilities"]}
        availability = data["availability"]
        records = [_record(unit, names, codes, availability) for unit in data["units"]]
        factions = [row["name"] for row in data["factions"]]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, IndexError) as exc:
        raise ValueError("That is not a Master Unit List data file") from exc
    if not records:
        raise ValueError("The data file contains no units")

    with session_scope() as session:
        session.execute(delete(MulUnitRecord))
        session.add_all(records)

    known = mul_service.get_factions()
    unknown = [name for name in factions if not mul_service.find_by_name(known, name)]
    logger.info("mul_data_imported", units=len(records), unknown_factions=len(unknown))
    return ImportResult(units=len(records), unknown_factions=unknown)


def _record(
    unit: dict[str, Any],
    names: dict[str, dict[int, str]],
    codes: dict[int, str],
    availability: dict[str, Any],
) -> MulUnitRecord:
    chassis = str(unit["n"])
    model = str(unit.get("m") or "")
    by_era = {
        str(era_id): availability["d"][index]
        for era_id, index in availability["u"].get(unit["id"], [])
    }
    return MulUnitRecord(
        id=str(unit["id"]),
        chassis=chassis,
        model=model,
        search_name=mul_service.normalize_text(f"{chassis} {model}"),
        type_id=unit.get("t"),
        type_name=names["unit_types"].get(unit.get("t")),
        role=names["roles"].get(unit.get("r")),
        technology=names["technologies"].get(unit.get("te")),
        tonnage=int(unit.get("ton") or 0),
        point_value=int(unit.get("pv") or 0),
        battle_value=int(unit.get("bv") or 0),
        intro_year=unit.get("iy"),
        abilities=",".join(codes[a] for a in unit.get("ab", []) if a in codes),
        availability_json=json.dumps(by_era),
    )
