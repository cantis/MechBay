from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest
import structlog

# Ensure project root is on sys.path for 'import app'
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # pragma: no cover - defensive
    sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def default_sortie_max_pv(request, monkeypatch):
    """Give Aces Sorties a generous Maximum PV unless a test sets its own.

    A Sortie cannot be Ready without a Maximum PV; tests about other behaviour should not
    each have to enter one. Tests of the limit itself opt out with ``no_default_pv``.
    """
    if request.node.get_closest_marker('no_default_pv'):
        return
    from app.services import campaign_service

    original = campaign_service.create_aces_sortie

    def with_default(campaign_id, name, **kwargs):
        if kwargs.get('scenario_pv') in (None, '') and kwargs.get('max_pv') in (None, ''):
            kwargs['max_pv'] = 1000
        return original(campaign_id, name, **kwargs)

    monkeypatch.setattr(campaign_service, 'create_aces_sortie', with_default)


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path_factory, monkeypatch):
    """Keep tests out of the real data folder: documents.json and campaign backups."""
    from app.services import document_service

    directory = tmp_path_factory.mktemp('appdata')
    monkeypatch.setattr(document_service, 'get_app_data_dir', lambda: directory)
    return directory


@pytest.fixture(scope='function')
def app(isolated_data_dir):
    """Provide a fresh Flask app backed by an in-memory SQLite database per test.

    Using an in-memory database ensures tests never touch or clear production data.
    The schema is created at app init and discarded automatically when the engine
    is disposed at test end.

    Note: Uses file::memory:?cache=shared to allow multiple connections to share
    the same in-memory database within a single test.
    """
    structlog.reset_defaults()
    test_app = create_app(
        {
            'TESTING': True,
            # Use shared cache mode for in-memory database to allow multiple connections
            'DATABASE_URL': 'sqlite+pysqlite:///file::memory:?cache=shared&uri=true',
        }
    )
    yield test_app

    # Dispose engine to close all pooled connections and prevent ResourceWarning
    from app.extensions import db_session, engine

    db_session.remove()
    if engine is not None:
        engine.dispose()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def mini_data():
    return {
        'series': 'A',
        'unique_id': 1001,
        'prefix': 'WHM',
        'chassis': 'Warhammer',
        'type': 'Mech',
        'status': 'New',
        'tray_id': 'T1',
        'notes': 'First test mini',
    }


@pytest.fixture(autouse=True)
def clear_seed_data(app):
    """Clear any seed data and test data before each test to ensure clean state."""
    from app.extensions import db_session
    from app.models.aces_sortie_report import AcesSortieReport
    from app.models.alpha_strike_assignment import AlphaStrikeAssignment
    from app.models.alpha_strike_force import AlphaStrikeForce
    from app.models.campaign import Campaign
    from app.models.campaign_lance import CampaignLance
    from app.models.campaign_pilot import CampaignPilot
    from app.models.campaign_unit import CampaignUnit
    from app.models.contract import Contract
    from app.models.contract_unit import ContractUnit
    from app.models.damage_event import DamageEvent
    from app.models.force import Force
    from app.models.force_miniature import ForceMiniature
    from app.models.lance import Lance
    from app.models.lance_template import LanceTemplate
    from app.models.lance_template_miniature import LanceTemplateMiniature
    from app.models.miniature import Miniature
    from app.models.mul_card_stats import MulCardStats
    from app.models.mul_unit_record import MulUnitRecord
    from app.models.pilot_advancement_event import PilotAdvancementEvent
    from app.models.pilot_injury_event import PilotInjuryEvent
    from app.models.rearm_order import RearmOrder
    from app.models.repair_order import RepairOrder
    from app.models.sortie import Sortie
    from app.models.sortie_recon_action import SortieReconAction
    from app.models.sortie_unit import SortieUnit
    from app.models.story_keyword_event import StoryKeywordEvent
    from app.models.travel_event import TravelEvent
    from app.models.unit_configuration_event import UnitConfigurationEvent
    from app.models.warchest_transaction import WarchestTransaction

    # Use a fresh session for cleanup
    session = db_session()
    try:
        # Delete in reverse dependency order to avoid foreign key issues
        session.query(AcesSortieReport).delete()
        session.query(PilotAdvancementEvent).delete()
        session.query(SortieReconAction).delete()
        session.query(StoryKeywordEvent).delete()
        session.query(DamageEvent).delete()
        session.query(RepairOrder).delete()
        session.query(RearmOrder).delete()
        session.query(PilotInjuryEvent).delete()
        session.query(UnitConfigurationEvent).delete()
        session.query(SortieUnit).delete()
        session.query(Sortie).delete()
        session.query(WarchestTransaction).delete()
        session.query(TravelEvent).delete()
        session.query(ContractUnit).delete()
        session.query(Contract).delete()
        session.query(CampaignPilot).delete()
        session.query(CampaignUnit).delete()
        session.query(CampaignLance).delete()
        session.query(Campaign).delete()
        # ForceMiniature references both Lance and Miniature
        session.query(AlphaStrikeAssignment).delete()
        session.query(AlphaStrikeForce).delete()
        session.query(ForceMiniature).delete()
        # Lance references Force
        session.query(Lance).delete()
        # Force is standalone
        session.query(Force).delete()
        # LanceTemplateMiniature references LanceTemplate
        session.query(LanceTemplateMiniature).delete()
        # LanceTemplate is standalone
        session.query(LanceTemplate).delete()
        # Miniature is standalone
        session.query(Miniature).delete()
        session.query(MulUnitRecord).delete()
        session.query(MulCardStats).delete()

        session.commit()
        # Expire all cached objects to force fresh reads
        session.expire_all()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@pytest.fixture()
def sample_miniatures(client):
    """Create 20 realistic mixed mechs with varied factions for testing.

    Function scope ensures isolation. Parallel execution safe via process isolation.
    Cleanup automatic via in-memory DB teardown.

    Returns: List of miniature IDs created
    """
    from app.services.miniature_service import add_miniature

    # Generate unique series for this test run to avoid UNIQUE constraint violations
    test_series = f'TEST_{random.randint(1000, 9999)}'

    miniatures_data = [
        # Jade Falcon - Heavy/Assault
        {
            'series': test_series,
            'unique_id': 1,
            'prefix': 'WHM',
            'chassis': 'Warhammer WHM-6R',
            'type': 'Mech',
            'faction': 'Jade Falcon',
        },
        {
            'series': test_series,
            'unique_id': 2,
            'prefix': 'WHM',
            'chassis': 'Warhammer WHM-7M',
            'type': 'Mech',
            'faction': 'Jade Falcon',
        },
        # Clan Wolf - Assault
        {
            'series': test_series,
            'unique_id': 3,
            'prefix': 'AS7',
            'chassis': 'Atlas AS7-D',
            'type': 'Mech',
            'faction': 'Clan Wolf',
        },
        {
            'series': test_series,
            'unique_id': 4,
            'prefix': 'AS7',
            'chassis': 'Atlas AS7-K',
            'type': 'Mech',
            'faction': 'Clan Wolf',
        },
        # Davion - Heavy
        {
            'series': test_series,
            'unique_id': 5,
            'prefix': 'TBR',
            'chassis': 'Timber Wolf Prime',
            'type': 'Mech',
            'faction': 'Davion',
        },
        {
            'series': test_series,
            'unique_id': 6,
            'prefix': 'TBR',
            'chassis': 'Timber Wolf C',
            'type': 'Mech',
            'faction': 'Davion',
        },
        # Steiner - Heavy
        {
            'series': test_series,
            'unique_id': 7,
            'prefix': 'MAD',
            'chassis': 'Mad Cat Mk II',
            'type': 'Mech',
            'faction': 'Steiner',
        },
        {
            'series': 'B',
            'unique_id': 8,
            'prefix': 'MAD',
            'chassis': 'Mad Cat Prime',
            'type': 'Mech',
            'faction': 'Steiner',
        },
        # Kurita - Assault
        {
            'series': 'B',
            'unique_id': 9,
            'prefix': 'DWF',
            'chassis': 'Direwolf Prime',
            'type': 'Mech',
            'faction': 'Kurita',
        },
        {
            'series': 'B',
            'unique_id': 10,
            'prefix': 'DWF',
            'chassis': 'Direwolf A',
            'type': 'Mech',
            'faction': 'Kurita',
        },
        # Jade Falcon - Heavy
        {
            'series': 'B',
            'unique_id': 11,
            'prefix': 'SUM',
            'chassis': 'Summoner Prime',
            'type': 'Mech',
            'faction': 'Jade Falcon',
        },
        {
            'series': 'B',
            'unique_id': 12,
            'prefix': 'SUM',
            'chassis': 'Summoner B',
            'type': 'Mech',
            'faction': 'Jade Falcon',
        },
        # Marik - Medium
        {
            'series': 'B',
            'unique_id': 13,
            'prefix': 'SCR',
            'chassis': 'Stormcrow Prime',
            'type': 'Mech',
            'faction': 'Marik',
        },
        {
            'series': 'B',
            'unique_id': 14,
            'prefix': 'SCR',
            'chassis': 'Stormcrow C',
            'type': 'Mech',
            'faction': 'Marik',
        },
        # No faction - Light
        {
            'series': test_series,
            'unique_id': 15,
            'prefix': 'ADR',
            'chassis': 'Adder Prime',
            'type': 'Mech',
            'faction': None,
        },
        {
            'series': test_series,
            'unique_id': 16,
            'prefix': 'ADR',
            'chassis': 'Adder B',
            'type': 'Mech',
            'faction': None,
        },
        # Rasalhague - Light
        {
            'series': test_series,
            'unique_id': 17,
            'prefix': 'KFX',
            'chassis': 'Kit Fox Prime',
            'type': 'Mech',
            'faction': 'Rasalhague',
        },
        {
            'series': test_series,
            'unique_id': 18,
            'prefix': 'KFX',
            'chassis': 'Kit Fox C',
            'type': 'Mech',
            'faction': 'Rasalhague',
        },
        # Liao - Light
        {
            'series': test_series,
            'unique_id': 19,
            'prefix': 'MLX',
            'chassis': 'Mist Lynx Prime',
            'type': 'Mech',
            'faction': 'Liao',
        },
        {
            'series': 'C',
            'unique_id': 20,
            'prefix': 'MLX',
            'chassis': 'Mist Lynx B',
            'type': 'Mech',
            'faction': 'Liao',
        },
    ]

    mini_ids = []
    for data in miniatures_data:
        mini = add_miniature(data)
        mini_ids.append(mini.id)

    yield mini_ids
    # Cleanup handled by function-scoped app context teardown


@pytest.fixture()
def minimal_force(client, sample_miniatures):
    """Create a minimal force (1 lance, 2 mechs) for fast unit tests.

    Returns: Force ID
    """
    from app.services.force_service import add_miniature_to_lance, create_empty_lance, create_force

    force = create_force('Jade Falcon Scout')
    lance = create_empty_lance(force.id, 'Alpha Lance')

    # Add 2 Jade Falcon Warhammers
    add_miniature_to_lance(sample_miniatures[0], lance.id)
    add_miniature_to_lance(sample_miniatures[1], lance.id)

    yield force.id
    # Cleanup handled by function-scoped app context teardown


@pytest.fixture()
def realistic_force(client, sample_miniatures):
    """Create a realistic force (4 lances, 4 mechs each) for integration tests.

    All mechs assigned to Clan Wolf faction (realistic single-faction force).
    Uses mixed mech types: Atlas, Timber Wolf, Mad Cat, Direwolf, etc.

    Returns: Force ID
    """
    from app.services.force_service import add_miniature_to_lance, create_empty_lance, create_force
    from app.services.miniature_service import update_miniature

    # Override factions to Clan Wolf for realistic single-faction force
    for mini_id in sample_miniatures[:16]:
        update_miniature(mini_id, {'faction': 'Clan Wolf'})

    force = create_force('Clan Wolf Hunters')
    lance_names = ['Alpha Lance', 'Bravo Lance', 'Charlie Lance', 'Delta Lance']

    for i, lance_name in enumerate(lance_names):
        lance = create_empty_lance(force.id, lance_name)
        # Assign 4 mechs per lance
        for j in range(4):
            mini_idx = i * 4 + j
            add_miniature_to_lance(sample_miniatures[mini_idx], lance.id)

    yield force.id
    # Cleanup handled by function-scoped app context teardown


@pytest.fixture()
def multiple_forces(client, sample_miniatures):
    """Create 3 forces with different factions and sizes for testing.

    Returns: Dict of {name: force_id}
    """
    from app.services.force_service import add_miniature_to_lance, create_empty_lance, create_force

    forces = {}

    # Small Jade Falcon force (1 lance, 4 mechs)
    force1 = create_force('Jade Falcon Strikers')
    lance1 = create_empty_lance(force1.id, 'Alpha Lance')
    for i in range(4):
        add_miniature_to_lance(sample_miniatures[i], lance1.id)
    forces['Jade Falcon Strikers'] = force1.id

    # Medium Clan Wolf force (2 lances, 8 mechs)
    force2 = create_force('Wolf Hunters')
    for i in range(2):
        lance = create_empty_lance(force2.id, f'Lance {i + 1}')
        for j in range(4):
            add_miniature_to_lance(sample_miniatures[4 + i * 4 + j], lance.id)
    forces['Wolf Hunters'] = force2.id

    # Large Steiner force (3 lances, 12 mechs)
    force3 = create_force('Steiner Scouts')
    for i in range(3):
        lance = create_empty_lance(force3.id, f'Lance {i + 1}')
        for j in range(4):
            if (8 + i * 4 + j) < len(sample_miniatures):
                add_miniature_to_lance(sample_miniatures[8 + i * 4 + j], lance.id)
    forces['Steiner Scouts'] = force3.id

    yield forces
    # Cleanup handled by function-scoped app context teardown


@pytest.fixture()
def sample_template(client):
    """Create a standard lance template for testing.

    Returns: Template ID
    """
    from app.services.lance_template_service import create_template

    template = create_template(
        name='Standard Assault Lance',
        chassis_patterns=['Atlas', 'Warhammer', 'Timber Wolf', 'Mad Cat'],
        description='Heavy assault configuration',
    )

    yield template.id
    # Cleanup handled by function-scoped app context teardown


def validate_expunged_object(obj, *attributes):
    """Helper to validate object is accessible outside session (expunged correctly).

    Args:
        obj: SQLAlchemy model instance to test
        *attributes: Attribute names to access (e.g., 'name', 'id', 'lances')

    Raises:
        AssertionError: If object raises DetachedInstanceError
    """
    from sqlalchemy.orm.exc import DetachedInstanceError

    for attr in attributes:
        try:
            _ = getattr(obj, attr)
        except DetachedInstanceError as e:
            raise AssertionError(f'Object {obj} not properly expunged - cannot access {attr}: {e}') from e


def assert_single_active_force(forces):
    """Helper to assert exactly one force is active.

    Args:
        forces: List of Force objects

    Raises:
        AssertionError: If count of active forces != 1
    """
    active_count = sum(1 for f in forces if f.is_active)
    assert active_count == 1, f'Expected 1 active force, found {active_count}'


def assert_force_structure(force, expected_lance_count, expected_miniature_count):
    """Helper to assert force has expected structure.

    Args:
        force: Force object
        expected_lance_count: Expected number of lances
        expected_miniature_count: Expected total miniatures across all lances

    Raises:
        AssertionError: If structure doesn't match expectations
    """
    assert len(force.lances) == expected_lance_count, (
        f'Expected {expected_lance_count} lances, found {len(force.lances)}'
    )

    total_miniatures = sum(len(lance.miniatures) for lance in force.lances)
    assert total_miniatures == expected_miniature_count, (
        f'Expected {expected_miniature_count} miniatures, found {total_miniatures}'
    )


def prepare_aces_ready(campaign_id: int, sortie_id: int, *, pilots: int = 2) -> None:
    """Give an Aces Sortie what Ready now requires: 2 Named Pilots and a Force Commander."""
    from app.extensions import session_scope
    from app.models.campaign_pilot import CampaignPilot
    from app.models.campaign_unit import CampaignUnit
    from app.models.sortie_unit import SortieUnit
    from app.services import aces_pilot_service, aces_sortie_service, contract_service

    with session_scope() as session:
        for unit in session.query(CampaignUnit).filter_by(campaign_id=campaign_id):
            if not unit.unit_type_name:
                unit.unit_type_name = 'BattleMech'
        for row in session.query(SortieUnit).filter_by(sortie_id=sortie_id):
            if not row.unit_type_name:
                row.unit_type_name = 'BattleMech'
        living = (
            session.query(CampaignPilot)
            .filter(
                CampaignPilot.campaign_id == campaign_id,
                CampaignPilot.status == 'alive',
                CampaignPilot.pilot_type.is_not(None),
            )
            .count()
        )
    for index in range(max(0, pilots - living)):
        aces_pilot_service.create_aces_pilot(
            campaign_id,
            f'Pilot{living + index + 1}',
            'BM',
            skill_sp=150,
            edge_sp=0,
            ability_sp=0,
        )
    with session_scope() as session:
        pilot_id = (
            session.query(CampaignPilot.id)
            .filter(CampaignPilot.campaign_id == campaign_id, CampaignPilot.pilot_type == 'BM')
            .order_by(CampaignPilot.id)
            .first()[0]
        )
        row_id = session.query(SortieUnit.id).filter_by(sortie_id=sortie_id).order_by(SortieUnit.id).first()[0]
    contract_service.assign_sortie_pilot(row_id, pilot_id)
    aces_sortie_service.set_force_commander(sortie_id, pilot_id)


def aces_after_inputs(sortie_id: int, damage: str = 'none', flags: dict | None = None, **overrides):
    """After-Sortie inputs for an Aces Sortie: one damage result for all units, first pilot MVP."""
    from app.services import contract_service

    sortie = contract_service.get_sortie_by_id(sortie_id)
    flags = flags or {}
    inputs = {
        'unit_results': [
            {'sortie_unit_id': row.id, 'damage_outcome': damage, **flags.get(row.id, {})} for row in sortie.units
        ],
        'mvp_pilot_id': next((r.campaign_pilot_id for r in sortie.units if r.campaign_pilot_id), None),
        'max_pilot_sp': 0,
    }
    inputs.update(overrides)
    return inputs


def apply_aces(sortie_id: int, damage: str = 'none', flags: dict | None = None, **overrides):
    from app.services import aces_after_action_service

    return aces_after_action_service.apply_aces_after_action(
        sortie_id, aces_after_inputs(sortie_id, damage, flags, **overrides)
    )


def finish_aces(sortie_id: int, damage: str = 'none', flags: dict | None = None, **overrides):
    """Apply, put every pilot's SP into Skill, and finalize."""
    apply_aces(sortie_id, damage, flags, **overrides)
    return finalize_aces(sortie_id)


def finalize_aces(sortie_id: int):
    """Put every pending pilot share into Skill, then finalize the Sortie."""
    from app.services import aces_after_action_service as svc

    for item in svc.pending_shares(sortie_id):
        svc.allocate_pilot_share(
            sortie_id,
            item['share'].campaign_pilot_id,
            skill_sp=item['total'],
            edge_sp=0,
            ability_sp=0,
        )
    return svc.finalize_aces_sortie(sortie_id)


def mul_bundle(*units: dict) -> str:
    """A minimal Master Unit List data file. Units are available to faction 29 in era 5."""
    return json.dumps(
        {
            'unit_types': [{'id': 1, 'name': 'BattleMech'}, {'id': 4, 'name': 'Combat Vehicle'}],
            'roles': [{'id': 3, 'name': 'Brawler'}],
            'technologies': [{'id': 1, 'name': 'Inner Sphere'}],
            'abilities': [{'id': 1, 'code': 'OMNI'}, {'id': 2, 'code': 'ENE'}],
            'factions': [{'id': 29, 'name': 'Federated Suns'}],
            'availability': {'d': [[29]], 'u': {unit['id']: [[5, 0]] for unit in units}},
            'units': list(units),
        }
    )


def mul_unit(unit_id: str, model: str, **overrides) -> dict:
    return {
        'id': unit_id,
        'n': 'Warhammer',
        'm': model,
        't': 1,
        'r': 3,
        'te': 1,
        'ton': 70,
        'pv': 32,
        'bv': 1299,
        'iy': 2515,
        'ab': [],
        **overrides,
    }


@pytest.fixture()
def mul_data(app):
    """Import a small unit list."""
    from app.services.mul_import_service import import_bundle

    import_bundle(
        mul_bundle(
            mul_unit('26EAC3W4PR', 'WHM-6R'),
            mul_unit('Q18VJ9QE1H', 'WHM-7A', pv=34, ab=[2]),
        )
    )
