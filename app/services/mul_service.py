"""Local Master Unit List (MUL) lookups.

The MUL has no API and blocks scripted requests, so units are searched in the tables filled
by ``mul_import_service`` and Alpha Strike card stats come from ``mul_card_service``.
Unit dicts keep the field names of the retired QuickList API because assigned units store
them as snapshots.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import select

from ..extensions import session_scope
from ..models.mul_card_stats import MulCardStats
from ..models.mul_unit_record import MulUnitRecord

logger = structlog.get_logger()

MUL_SITE_URL = "https://masterunitlist.battletech.com"
NO_DATA_MESSAGE = "No Master Unit List data yet. Import it on the MUL Data page."
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Types the MUL lists separately that one MechBay miniature type can stand for.
_TYPE_GROUPS: dict[int, tuple[int, ...]] = {4: (4, 3), 5: (5, 10), 6: (6, 2)}


@dataclass(frozen=True)
class MulUnit:
    id: str
    name: str
    class_name: str
    variant: str
    tonnage: int
    point_value: int
    unit_type_id: int | None
    unit_type_name: str | None
    role: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "class_name": self.class_name,
            "variant": self.variant,
            "tonnage": self.tonnage,
            "point_value": self.point_value,
            "unit_type_id": self.unit_type_id,
            "unit_type_name": self.unit_type_name,
            "role": self.role,
        }


def _load_json(filename: str) -> list[dict] | dict:
    return json.loads((_DATA_DIR / filename).read_text(encoding="utf-8"))


def get_factions() -> list[dict]:
    return _load_json("mul_factions.json")  # type: ignore[return-value]


def get_eras() -> list[dict]:
    return _load_json("mul_eras.json")  # type: ignore[return-value]


def get_faction_by_id(faction_id: int) -> dict | None:
    return next((f for f in get_factions() if f["id"] == faction_id), None)


def get_era_by_id(era_id: int) -> dict | None:
    return next((e for e in get_eras() if e["id"] == era_id), None)


def normalize_text(value: str | None) -> str:
    """Lower-case, accent-free text with plain dashes and quotes, for matching names."""
    decomposed = unicodedata.normalize("NFKD", html.unescape(value or ""))
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    plain = plain.translate(str.maketrans({"–": "-", "—": "-", "’": "'", "“": '"', "”": '"'}))
    return " ".join(plain.casefold().split())


def _canonical_list_name(name: str) -> str:
    """Translate a faction or era name from the old MUL into the new MUL's spelling."""
    key = normalize_text(name)
    if key == "early succession wars":
        return "early succession war"
    match = re.fullmatch(r"free worlds league \((.+)\)", key)
    return f"{match.group(1)} (fwl)" if match else key


def find_by_name(entries: list[dict], name: str | None) -> dict | None:
    """Find a faction or era by its old or new name."""
    if not name:
        return None
    wanted = _canonical_list_name(name)
    return next((e for e in entries if normalize_text(e["name"]) == wanted), None)


def map_miniature_type_to_mul(miniature_type: str | None) -> int | None:
    if not miniature_type:
        return None
    wanted = miniature_type.strip().lower()
    mapping: dict = _load_json("mul_unit_types.json")  # type: ignore[assignment]
    return next((v["id"] for k, v in mapping.items() if k.lower() == wanted), None)


def parse_unit_id(value: Any) -> str:
    """Validate a unit id arriving from a request."""
    text = str(value or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z]{1,16}", text):
        raise ValueError("Select a unit from the search results")
    return text


def parse_mul_unit(raw: dict[str, Any]) -> MulUnit:
    unit_type = raw.get("Type") or {}
    role = raw.get("Role") or {}
    return MulUnit(
        id=str(raw["Id"]),
        name=raw.get("Name", ""),
        class_name=raw.get("Class", ""),
        variant=raw.get("Variant", ""),
        tonnage=int(raw.get("Tonnage") or 0),
        point_value=int(raw.get("BFPointValue") or 0),
        unit_type_id=unit_type.get("Id"),
        unit_type_name=unit_type.get("Name"),
        role=role.get("Name") if role.get("Name") != "None" else None,
    )


def parse_move(value: str | None) -> list[tuple[int, str]]:
    """Read a card move such as ``14"/10"j`` into (inches, motive code) pairs.

    Quote marks are optional and may be mistyped. Returns nothing if any part is unreadable.
    """
    parts = []
    for part in str(value or "").split("/"):
        match = re.fullmatch(r"\s*(\d{1,3})[\s\"'”″’]*([a-z]?)\s*", part, re.IGNORECASE)
        if not match:
            return []
        parts.append((int(match.group(1)), match.group(2).lower()))
    return parts


def format_move(parts: list[tuple[int, str]]) -> str:
    """Write move parts the way cards print them. Aerospace thrust has no inch mark."""
    return "/".join(
        f"{inches}{code}" if code in ("a", "p") else f'{inches}"{code}' for inches, code in parts
    )


def tmm_from_move(bf_move: str | None) -> int | None:
    """Derive Alpha Strike TMM from BFMove when no TMM is recorded."""
    if not bf_move:
        return None
    match = re.search(r"(\d+)\s*\"", str(bf_move))
    if not match:
        return None
    inches = int(match.group(1))
    if inches < 6:
        return 0
    if inches <= 8:
        return 1
    if inches <= 12:
        return 2
    if inches <= 18:
        return 3
    return 4


def _resolve_bf_tmm(raw: dict[str, Any]) -> int | None:
    """Return card TMM, deriving from movement when it is missing."""
    mul_tmm = raw.get("BFTMM")
    if mul_tmm not in (None, False, "", 0):
        return int(mul_tmm)
    return tmm_from_move(raw.get("BFMove"))


def unit_page_url(unit_id: Any) -> str | None:
    """Link to a unit's MUL page. Numeric ids come from the retired site and have none."""
    text = str(unit_id or "")
    return None if not text or text.isdigit() else f"{MUL_SITE_URL}/u/{text}"


def card_from_raw(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract Alpha Strike card stats from a unit snapshot."""
    return {
        "image_url": raw.get("ImageUrl"),
        "rules": raw.get("Rules"),
        "tro": raw.get("TRO"),
        "rs": raw.get("RS"),
        "bf_type": raw.get("BFType"),
        "bf_size": raw.get("BFSize"),
        "bf_move": raw.get("BFMove"),
        "bf_tmm": _resolve_bf_tmm(raw),
        "bf_armor": raw.get("BFArmor"),
        "bf_structure": raw.get("BFStructure"),
        "bf_threshold": raw.get("BFThreshold"),
        "damage_short": raw.get("BFDamageShort"),
        "damage_medium": raw.get("BFDamageMedium"),
        "damage_long": raw.get("BFDamageLong"),
        "damage_extreme": raw.get("BFDamageExtreme"),
        "damage_short_min": raw.get("BFDamageShortMin"),
        "damage_medium_min": raw.get("BFDamageMediumMin"),
        "damage_long_min": raw.get("BFDamageLongMin"),
        "damage_extreme_min": raw.get("BFDamageExtemeMin"),
        "bf_overheat": raw.get("BFOverheat"),
        "bf_abilities": raw.get("BFAbilities"),
        "has_stats": not raw.get("NeedsCardStats"),
        "mul_url": unit_page_url(raw.get("Id")),
    }


def unit_picker_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Full unit record for the variant picker table and card preview."""
    data = parse_mul_unit(raw).to_dict()
    card = card_from_raw(raw)
    data["card"] = card
    # Flatten card stats so the picker works even if the client only reads top-level keys.
    data.update(card)
    return data


def has_data() -> bool:
    with session_scope() as session:
        return session.execute(select(MulUnitRecord.id).limit(1)).first() is not None


def _snapshot(record: MulUnitRecord, stats_json: str | None) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "Id": record.id,
        "Name": f"{record.chassis} {record.model}".strip(),
        "Class": record.chassis,
        "Variant": record.model,
        "Tonnage": record.tonnage,
        "BattleValue": record.battle_value,
        "BFPointValue": record.point_value,
        "DateIntroduced": str(record.intro_year or ""),
        "Technology": {"Name": record.technology},
        "Type": {"Id": record.type_id, "Name": record.type_name},
        "Role": {"Name": record.role},
        "BFAbilities": record.abilities,
    }
    if stats_json:
        raw.update(json.loads(stats_json))
    else:
        raw["NeedsCardStats"] = True
    return raw


def _available(record: MulUnitRecord, faction_id: int, era_id: int) -> bool:
    return faction_id in json.loads(record.availability_json).get(str(era_id), [])


def _check_filters(faction_id: int, era_id: int) -> None:
    if not has_data():
        raise RuntimeError(NO_DATA_MESSAGE)
    if not get_faction_by_id(faction_id) or not get_era_by_id(era_id):
        raise ValueError("The saved faction or era is not in the new MUL. Choose it again.")


def _matching_snapshots(
    name: str, faction_id: int, era_id: int, unit_type_id: int | None
) -> list[dict[str, Any]]:
    _check_filters(faction_id, era_id)
    stmt = (
        select(MulUnitRecord, MulCardStats.stats_json)
        .outerjoin(MulCardStats, MulCardStats.unit_id == MulUnitRecord.id)
        .where(MulUnitRecord.search_name.contains(normalize_text(name), autoescape=True))
    )
    if unit_type_id is not None:
        types = _TYPE_GROUPS.get(unit_type_id, (unit_type_id,))
        stmt = stmt.where(MulUnitRecord.type_id.in_(types))
    with session_scope() as session:
        return [
            _snapshot(record, stats)
            for record, stats in session.execute(stmt).all()
            if _available(record, faction_id, era_id)
        ]


def search_variants(
    name: str,
    *,
    faction_id: int,
    era_id: int,
    unit_type_id: int | None = None,
) -> list[dict[str, Any]]:
    """Search for variants matching chassis name, faction, and era."""
    units = [
        unit_picker_dict(raw)
        for raw in _matching_snapshots(name, faction_id, era_id, unit_type_id)
    ]
    # Prefer entries with Alpha Strike point values
    return sorted(units, key=lambda u: (-(u["point_value"] > 0), u["variant"]))


def chassis_has_variants(
    chassis: str,
    *,
    faction_id: int,
    era_id: int,
    unit_type_id: int | None = None,
) -> bool | None:
    """Whether the chassis has a variant for faction and era; None when that is unknown."""
    if not chassis.strip():
        return False
    try:
        return len(
            search_variants(
                chassis,
                faction_id=faction_id,
                era_id=era_id,
                unit_type_id=unit_type_id,
            )
        ) > 0
    except (RuntimeError, ValueError):
        logger.warning("mul_availability_check_failed", chassis=chassis)
        return None


def batch_chassis_availability(
    keys: set[tuple[str, int | None]],
    *,
    faction_id: int,
    era_id: int,
) -> dict[tuple[str, int | None], bool | None]:
    """Check availability once per unique chassis and type combination."""
    return {
        key: chassis_has_variants(
            key[0],
            faction_id=faction_id,
            era_id=era_id,
            unit_type_id=key[1],
        )
        for key in keys
    }


def get_unit_snapshot(unit_id: str) -> dict[str, Any]:
    """Return one unit by id, with its saved card stats if any."""
    with session_scope() as session:
        record = session.get(MulUnitRecord, unit_id)
        if not record:
            raise ValueError(f"MUL unit {unit_id} not found")
        stats = session.get(MulCardStats, unit_id)
        return _snapshot(record, stats.stats_json if stats else None)


def find_unit_in_search_results(
    name: str,
    mul_unit_id: str,
    *,
    faction_id: int,
    era_id: int,
    unit_type_id: int | None = None,
) -> dict[str, Any]:
    """Return the snapshot for a unit id that the filtered search would list."""
    for raw in _matching_snapshots(name, faction_id, era_id, unit_type_id):
        if raw["Id"] == str(mul_unit_id):
            return raw
    raise ValueError(f"Variant id {mul_unit_id} not found for {name!r}")
