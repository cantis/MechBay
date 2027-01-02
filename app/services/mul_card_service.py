"""Save Alpha Strike card stats, read from a MUL unit page or typed in by hand."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..extensions import session_scope
from ..models.alpha_strike_assignment import AlphaStrikeAssignment
from ..models.campaign_unit import CampaignUnit
from ..models.force_miniature import ForceMiniature
from ..models.mul_card_stats import MulCardStats
from ..models.mul_unit_record import MulUnitRecord
from ..models.sortie import Sortie
from ..models.sortie_unit import SortieUnit
from ..models.unit_configuration_event import UnitConfigurationEvent
from . import document_service, mul_service

logger = structlog.get_logger()

_SNAPSHOT_MODELS = (AlphaStrikeAssignment, CampaignUnit, SortieUnit, UnitConfigurationEvent)
_MAX_PASTE = 20_000
_LABELS = {
    'size': 'BFSize',
    'move': 'BFMove',
    'tmm': 'BFTMM',
    'armor': 'BFArmor',
    'struct': 'BFStructure',
}
_REQUIRED = ('BFSize', 'BFMove', 'BFArmor', 'BFStructure', 'BFDamageShort')
_BAD_PASTE = 'That is not a copy made by the MechBay bookmarklet on a MUL unit page'


@dataclass(frozen=True)
class SavedCard:
    unit_id: str
    name: str
    warning: str | None


@dataclass(frozen=True)
class CardRef:
    unit_id: str
    name: str
    url: str | None


def _read_paste(text: str) -> tuple[str, list[str]]:
    if len(text) > _MAX_PASTE:
        raise ValueError(_BAD_PASTE)
    try:
        data = json.loads(text)
        unit_id = mul_service.parse_unit_id(data['uid'])
        tokens = [str(token).strip() for token in data['tokens']]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(_BAD_PASTE) from exc
    return unit_id, [token for token in tokens if token]


def parse_stats(tokens: list[str], role: str | None = None) -> dict[str, Any]:
    """Turn the text of a unit page's stats block into snapshot fields."""
    stats: dict[str, Any] = {'BFOverheat': 0}
    specials: list[str] = []
    skip = {'alpha strike stats', 'special', 'special:', 'specials', 'specials:'}
    skip.add((role or '').casefold())
    index = 0
    while index < len(tokens):
        token = tokens[index]
        key = token.casefold()
        index += 1
        if key == 'pv' or key in _LABELS:
            if index < len(tokens) and key != 'pv':
                value = tokens[index]
                field = _LABELS[key]
                if field == 'BFMove':
                    stats[field] = value
                elif value.isdigit():
                    stats[field] = int(value)
            index += 1
        elif damage := re.fullmatch(r'DMG\s+([\d*/\s—-]+)', token, re.IGNORECASE):
            ranges = ('Short', 'Medium', 'Long', 'Extreme')
            for name, value in zip(ranges, damage.group(1).split('/'), strict=False):
                value = value.strip()
                stats[f'BFDamage{name}'] = int(value.rstrip('*') or 0) if value[:1].isdigit() else 0
                # The misspelling matches the field name stored in existing snapshots.
                minimal = 'Exteme' if name == 'Extreme' else name
                stats[f'BFDamage{minimal}Min'] = value.endswith('*')
        elif match := re.fullmatch(r'(OV|TH)\s+(\d+)', token, re.IGNORECASE):
            field = 'BFOverheat' if match.group(1).upper() == 'OV' else 'BFThreshold'
            stats[field] = int(match.group(2))
        elif key not in skip:
            specials.append(token.strip(' ,'))
    missing = [field.removeprefix('BF') for field in _REQUIRED if field not in stats]
    if missing:
        raise ValueError(f'The copied page is missing: {", ".join(missing)}')
    if specials:
        stats['BFAbilities'] = ','.join(specials)
    return stats


def save_from_paste(text: str, *, expected_unit_id: str | None = None) -> SavedCard:
    """Cache the pasted stats and fill them into units already assigned that variant."""
    unit_id, tokens = _read_paste(text)
    if expected_unit_id and unit_id != expected_unit_id:
        raise ValueError('Those stats are for a different unit than the one selected')
    return save_tokens(unit_id, tokens)


def save_tokens(unit_id: str, tokens: list[str]) -> SavedCard:
    """Save the text read from a unit page's stats block."""
    raw = mul_service.get_unit_snapshot(unit_id)
    stats = parse_stats(tokens, (raw.get('Role') or {}).get('Name'))

    warning = None
    if raw.get('BFAbilities') and 'BFAbilities' not in stats:
        warning = (
            'No special abilities were read from the page, so only their codes are shown. '
            f'Expected: {raw["BFAbilities"]}'
        )

    _store(unit_id, stats)
    return SavedCard(unit_id=unit_id, name=raw['Name'], warning=warning)


def _whole_number(values: Mapping[str, Any], key: str, *, required: bool) -> int | None:
    text = str(values.get(key, '')).strip()
    if not text:
        if required:
            raise ValueError(f'Enter {key.title()}')
        return None
    if not re.fullmatch(r'\d{1,3}', text):
        raise ValueError(f'{key.title()} must be a whole number')
    return int(text)


def parse_manual(values: Mapping[str, Any]) -> dict[str, Any]:
    """Turn the typed card fields into snapshot fields."""
    parts = mul_service.parse_move(values.get('move'))
    if not parts:
        raise ValueError('Enter Move as printed on the card, such as 8", 10"j or 14"/10"j')
    move = mul_service.format_move(parts)
    stats: dict[str, Any] = {
        'BFSize': _whole_number(values, 'size', required=True),
        'BFMove': move,
        'BFArmor': _whole_number(values, 'armor', required=True),
        'BFStructure': _whole_number(values, 'structure', required=True),
        'BFOverheat': _whole_number(values, 'overheat', required=False) or 0,
    }
    for key, field in (('tmm', 'BFTMM'), ('threshold', 'BFThreshold')):
        number = _whole_number(values, key, required=False)
        if number is not None:
            stats[field] = number

    for key in ('short', 'medium', 'long', 'extreme'):
        text = str(values.get(key, '')).strip()
        if not text and key == 'short':
            raise ValueError('Enter Short damage')
        match = re.fullmatch(r'(\d{1,3})?(\*)?|[-—]', text)
        if not match:
            raise ValueError(f'{key.title()} damage must be a number, such as 2 or 0*')
        name = key.title()
        minimal = 'Exteme' if key == 'extreme' else name
        stats[f'BFDamage{name}'] = int(match.group(1) or 0)
        stats[f'BFDamage{minimal}Min'] = bool(match.group(2))

    abilities = str(values.get('abilities', '')).strip()
    if len(abilities) > 500:
        raise ValueError('Special abilities are too long')
    if abilities:
        stats['BFAbilities'] = ','.join(a.strip() for a in abilities.split(',') if a.strip())
    return stats


def save_manual(unit_id: str, values: Mapping[str, Any]) -> SavedCard:
    """Cache stats typed in by hand, replacing any saved before."""
    unit_id = mul_service.parse_unit_id(unit_id)
    raw = mul_service.get_unit_snapshot(unit_id)
    _store(unit_id, parse_manual(values))
    return SavedCard(unit_id=unit_id, name=raw['Name'], warning=None)


def _store(unit_id: str, stats: dict[str, Any]) -> None:
    with session_scope() as session:
        row = session.get(MulCardStats, unit_id)
        previous = json.loads(row.stats_json) if row else None
        if row:
            row.stats_json = json.dumps(stats)
        else:
            session.add(MulCardStats(unit_id=unit_id, stats_json=json.dumps(stats)))
        record = session.get(MulUnitRecord, unit_id)
        listed_abilities = record.abilities if record else None
    _fill_snapshots(unit_id, stats, previous, listed_abilities)
    logger.info('mul_card_stats_saved', unit_id=unit_id)


def _is_history(session: Session, row: Any) -> bool:
    """Whether a snapshot records what was true when a Sortie was played or a unit changed."""
    if isinstance(row, UnitConfigurationEvent):
        return True
    if isinstance(row, SortieUnit):
        sortie = session.get(Sortie, row.sortie_id)
        return sortie is None or sortie.status != 'planning'
    return False


def _fill_snapshots(
    unit_id: str,
    stats: dict[str, Any],
    previous: dict[str, Any] | None,
    listed_abilities: str | None,
) -> None:
    """Put the stats into snapshots that lack them or still hold the previously saved ones."""
    force_ids: set[int] = set()
    with session_scope() as session:
        for model in _SNAPSHOT_MODELS:
            stmt = select(model).where(model.mul_unit_id == unit_id)
            for row in session.execute(stmt).scalars():
                raw = json.loads(row.mul_snapshot_json or '{}')
                if not raw.pop('NeedsCardStats', False):
                    if not previous or any(raw.get(k) != v for k, v in previous.items()):
                        continue
                    if _is_history(session, row):
                        continue
                    for key in previous:
                        raw.pop(key, None)
                    raw['BFAbilities'] = listed_abilities
                row.mul_snapshot_json = json.dumps({**raw, **stats})
                if isinstance(row, AlphaStrikeAssignment):
                    slot = session.get(ForceMiniature, row.force_miniature_id)
                    if slot:
                        force_ids.add(slot.lance.force_id)
    for force_id in force_ids:
        document_service.mark_force_dirty(force_id)


def form_values(unit_id: str) -> dict[str, str]:
    """Current card values of a unit, as the manual form shows them."""
    raw = mul_service.get_unit_snapshot(mul_service.parse_unit_id(unit_id))

    def text(field: str) -> str:
        value = raw.get(field)
        return '' if value is None else str(value)

    values = {
        'size': text('BFSize'),
        'move': text('BFMove'),
        'tmm': text('BFTMM'),
        'armor': text('BFArmor'),
        'structure': text('BFStructure'),
        'threshold': text('BFThreshold'),
        'overheat': text('BFOverheat'),
        'abilities': text('BFAbilities'),
    }
    for key in ('short', 'medium', 'long', 'extreme'):
        name = key.title()
        minimal = 'Exteme' if key == 'extreme' else name
        star = '*' if raw.get(f'BFDamage{minimal}Min') else ''
        values[key] = text(f'BFDamage{name}') + star
    return values


def saved_cards() -> list[CardRef]:
    """Variants whose card stats are cached."""
    stmt = select(MulUnitRecord).join(MulCardStats, MulCardStats.unit_id == MulUnitRecord.id)
    with session_scope() as session:
        cards = [
            CardRef(r.id, f'{r.chassis} {r.model}'.strip(), mul_service.unit_page_url(r.id))
            for r in session.execute(stmt).scalars()
        ]
    return sorted(cards, key=lambda card: card.name)


def missing_cards() -> list[CardRef]:
    """Variants in use that still have no card stats."""
    found: dict[str, CardRef] = {}
    with session_scope() as session:
        for model in (AlphaStrikeAssignment, CampaignUnit, SortieUnit):
            stmt = select(model).where(model.mul_unit_id.is_not(None))
            for row in session.execute(stmt).scalars():
                raw = json.loads(row.mul_snapshot_json or '{}')
                if raw.get('NeedsCardStats'):
                    unit_id = str(row.mul_unit_id)
                    found[unit_id] = CardRef(unit_id, raw.get('Name', unit_id), mul_service.unit_page_url(unit_id))
    return sorted(found.values(), key=lambda card: card.name)
