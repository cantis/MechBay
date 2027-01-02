"""Regression tests for problems found in code review."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.extensions import session_scope
from app.models.campaign import Campaign
from app.models.campaign_pilot import CampaignPilot
from app.models.campaign_unit import CampaignUnit
from app.models.contract import Contract
from app.models.contract_unit import ContractUnit
from app.models.sortie import Sortie
from app.models.sortie_unit import SortieUnit
from app.models.unit_configuration_event import UnitConfigurationEvent
from app.models.warchest_transaction import WarchestTransaction
from app.services import (
    after_action_service,
    alpha_strike_service,
    campaign_file_service,
    campaign_service,
    contract_service,
    force_service,
    mul_card_service,
    mul_import_service,
)
from tests.conftest import mul_bundle, mul_unit
from tests.test_aces_sorties import _ready_sortie, _setup

UNIT = 'REVIEW0001'


def _campaign(force_id: int, **changes: object) -> int:
    campaign_id = campaign_service.create_campaign_from_force(
        force_id, 'Review', starting_bt_year=3025, starting_bt_month=1
    ).id
    with session_scope() as session:
        campaign = session.get(Campaign, campaign_id)
        for name, value in changes.items():
            setattr(campaign, name, value)
    return campaign_id


def _units(campaign_id: int) -> list:
    return campaign_service.get_campaign_by_id(campaign_id).units


def _contract(session, campaign_id: int) -> int:
    contract = Contract(
        campaign_id=campaign_id,
        contract_number='1',
        name='Job',
        employer='Employer',
        type_of_action='Raid',
        length_months=2,
        start_campaign_month=1,
        end_campaign_month=2,
    )
    session.add(contract)
    session.flush()
    return contract.id


def test_purchase_debits_the_warchest(client, minimal_force):
    # The real MUL lookup, which is what used to close the purchase's session.
    mul_import_service.import_bundle(mul_bundle(mul_unit(UNIT, 'WHM-6R')))
    campaign_id = _campaign(minimal_force, ruleset='aces', warchest_balance=5000, mul_faction_id=29, mul_era_id=5)

    campaign_service.purchase_campaign_unit(campaign_id, UNIT, search_name='Warhammer')

    with session_scope() as session:
        charge = session.query(WarchestTransaction).order_by(WarchestTransaction.id.desc()).first()
        assert charge.actual_amount < 0
        assert session.get(Campaign, campaign_id).warchest_balance == 5000 + charge.actual_amount


def test_unit_with_history_cannot_be_deleted(client, minimal_force):
    campaign_id = _campaign(minimal_force)
    used, unused = [unit.id for unit in _units(campaign_id)][:2]
    with session_scope() as session:
        session.add(ContractUnit(contract_id=_contract(session, campaign_id), campaign_unit_id=used))

    with pytest.raises(ValueError, match='Retire'):
        campaign_service.delete_campaign_unit(used)
    assert campaign_service.delete_campaign_unit(unused)
    resp = client.post(f'/campaigns/units/{used}/delete', data={'campaign_id': campaign_id}, follow_redirects=True)

    assert 'Retire it instead' in resp.get_data(as_text=True)
    # The campaign can still be saved and loaded.
    campaign_file_service.import_campaign(campaign_file_service.export_campaign(campaign_id))


def test_aces_abilities_cannot_be_edited_and_omitted_fields_are_kept(client, minimal_force):
    campaign_id = _campaign(minimal_force, ruleset='aces')
    with session_scope() as session:
        pilot = CampaignPilot(
            campaign_id=campaign_id, name='Hawk', pilot_type='MW', edge_abilities='Marksman', notes='keep me'
        )
        session.add(pilot)
        session.flush()
        pilot_id = pilot.id

    with pytest.raises(ValueError):
        campaign_service.update_campaign_pilot(pilot_id, edge_abilities='Marksman, Bulwark')
    client.post(f'/campaigns/pilots/{pilot_id}/update', data={'campaign_id': campaign_id, 'name': 'Hawkeye'})

    with session_scope() as session:
        stored = session.get(CampaignPilot, pilot_id)
        assert (stored.name, stored.edge_abilities, stored.notes) == ('Hawkeye', 'Marksman', 'keep me')


def test_aces_unit_cannot_be_reconfigured_outside_a_sortie(client, minimal_force):
    campaign_id = _campaign(minimal_force, ruleset='aces', mul_faction_id=29, mul_era_id=5)
    unit_id = _units(campaign_id)[0].id

    with pytest.raises(ValueError, match='preparing a Sortie'):
        after_action_service.reconfigure_omni_from_search(unit_id, UNIT)


def test_card_correction_leaves_history_alone(client, minimal_force):
    mul_import_service.import_bundle(mul_bundle(mul_unit(UNIT, 'WHM-6R')))
    card = {'size': '3', 'move': '8', 'armor': '5', 'structure': '6', 'short': '3'}
    mul_card_service.save_manual(UNIT, card)
    snapshot = json.dumps(mul_card_service.mul_service.get_unit_snapshot(UNIT))
    campaign_id = _campaign(minimal_force)
    unit_id = _units(campaign_id)[0].id

    with session_scope() as session:
        contract_id = _contract(session, campaign_id)
        rows = []
        for status in ('planning', 'closed'):
            sortie = Sortie(
                campaign_id=campaign_id, contract_id=contract_id, name=status, status=status, campaign_month=1
            )
            session.add(sortie)
            session.flush()
            row = SortieUnit(
                sortie_id=sortie.id,
                campaign_unit_id=unit_id,
                chassis='Warhammer',
                mul_unit_id=UNIT,
                mul_snapshot_json=snapshot,
                pilot_name='Crew',
            )
            session.add(row)
            rows.append(row)
        event = UnitConfigurationEvent(
            campaign_id=campaign_id,
            campaign_unit_id=unit_id,
            mul_unit_id=UNIT,
            mul_snapshot_json=snapshot,
        )
        session.add(event)
        session.flush()
        planning_id, closed_id, event_id = rows[0].id, rows[1].id, event.id

    mul_card_service.save_manual(UNIT, {**card, 'armor': '9'})

    with session_scope() as session:
        armor = [
            json.loads(session.get(model, key).mul_snapshot_json or '')['BFArmor']
            for model, key in ((SortieUnit, planning_id), (SortieUnit, closed_id), (UnitConfigurationEvent, event_id))
        ]
    assert armor == [9, 5, 5]


def test_roster_addition_takes_the_miniatures_variant(client, minimal_force, sample_miniatures):
    mul_import_service.import_bundle(mul_bundle(mul_unit(UNIT, 'WHM-6R')))
    campaign_id = _campaign(minimal_force)
    spare = force_service.create_force('Spare')
    lance = force_service.create_empty_lance(spare.id, 'Alpha')
    taken = {unit.miniature_id for unit in _units(campaign_id)}
    first, second = [mini_id for mini_id in sample_miniatures if mini_id not in taken][:2]
    force_service.add_miniature_to_lance(first, lance.id)

    with pytest.raises(ValueError, match='no Alpha Strike variant'):
        campaign_service.add_campaign_unit(campaign_id, second)

    alpha_strike_service.enable_alpha_strike(spare.id, mul_faction_id=29, mul_era_id=5)
    slot = force_service.get_force_by_id(spare.id).lances[0].miniatures[0].id
    alpha_strike_service.assign_variant(spare.id, slot, UNIT, search_name='Warhammer')
    added = campaign_service.add_campaign_unit(campaign_id, first)

    assert added.point_value and added.mul_unit_id == UNIT
    assert added.id in [unit.id for unit in contract_service.eligible_campaign_units(campaign_id)]


def test_removing_a_unit_used_in_two_sorties_is_refused_cleanly(client, minimal_force):
    campaign_id = _campaign(minimal_force)
    unit_id = _units(campaign_id)[0].id
    with session_scope() as session:
        contract_id = _contract(session, campaign_id)
        session.add(ContractUnit(contract_id=contract_id, campaign_unit_id=unit_id))
        for name in ('one', 'two'):
            sortie = Sortie(
                campaign_id=campaign_id, contract_id=contract_id, name=name, status='closed', campaign_month=1
            )
            session.add(sortie)
            session.flush()
            session.add(
                SortieUnit(sortie_id=sortie.id, campaign_unit_id=unit_id, chassis='Warhammer', pilot_name='Crew')
            )

    with pytest.raises(ValueError, match='Ready or later'):
        contract_service.remove_unit_from_contract_roster(contract_id, unit_id)


def test_skill_zero_is_accepted_as_a_number(client, minimal_force):
    mul_import_service.import_bundle(mul_bundle(mul_unit(UNIT, 'WHM-6R')))
    alpha_strike_service.enable_alpha_strike(minimal_force, mul_faction_id=29, mul_era_id=5)
    slot = force_service.get_force_by_id(minimal_force).lances[0].miniatures[0].id
    alpha_strike_service.assign_variant(minimal_force, slot, UNIT, search_name='Warhammer')

    resp = client.post(f'/forces/{minimal_force}/alpha-strike/skill', json={'skill': 0})

    assert resp.status_code == 200


def test_report_of_an_unplayed_sortie_does_not_say_it_failed(client, minimal_force):
    campaign = campaign_service.create_campaign_from_force(minimal_force, 'Aces', ruleset='aces')
    sortie = campaign_service.create_aces_sortie(campaign.id, 'Not yet')

    page = client.get(f'/sorties/{sortie.id}/report').get_data(as_text=True)

    assert 'no report yet' in page
    assert 'This attempt failed' not in page


def _variant_on_spare_force(campaign, sample_miniatures) -> int:
    """A miniature outside the campaign, with an Alpha Strike variant chosen on another force."""
    mul_import_service.import_bundle(mul_bundle(mul_unit(UNIT, 'WHM-6R')))
    spare = force_service.create_force('Spare')
    lance = force_service.create_empty_lance(spare.id, 'Alpha')
    taken = {unit.miniature_id for unit in campaign.units}
    mini_id = next(mini_id for mini_id in sample_miniatures if mini_id not in taken)
    force_service.add_miniature_to_lance(mini_id, lance.id)
    alpha_strike_service.enable_alpha_strike(spare.id, mul_faction_id=29, mul_era_id=5)
    slot = force_service.get_force_by_id(spare.id).lances[0].miniatures[0].id
    alpha_strike_service.assign_variant(spare.id, slot, UNIT, search_name='Warhammer')
    return mini_id


def test_aces_roster_addition_is_a_purchase(client, minimal_force, sample_miniatures):
    campaign, _ = _setup(minimal_force)
    mini_id = _variant_on_spare_force(campaign, sample_miniatures)
    before = campaign.warchest_balance
    page = client.get(f'/campaigns/{campaign.id}/roster').get_data(as_text=True)

    client.post(f'/campaigns/{campaign.id}/units', data={'miniature_id': mini_id})

    assert '1280 SP' in page
    with session_scope() as session:
        assert session.get(Campaign, campaign.id).warchest_balance == before - 1280
        charge = session.query(WarchestTransaction).order_by(WarchestTransaction.id.desc()).first()
        assert (charge.transaction_type, charge.actual_amount) == ('unit_purchase', -1280)


def test_aces_roster_addition_needs_the_money_and_a_finalized_sortie(client, minimal_force, sample_miniatures):
    campaign, pilots = _setup(minimal_force)
    mini_id = _variant_on_spare_force(campaign, sample_miniatures)
    with session_scope() as session:
        session.get(Campaign, campaign.id).warchest_balance = 100

    with pytest.raises(ValueError, match='Insufficient Warchest'):
        campaign_service.add_campaign_unit(campaign.id, mini_id)
    sortie, _ = _ready_sortie(campaign, pilots)
    contract_service.mark_sortie_fought(sortie.id)
    with pytest.raises(ValueError, match='Finalize'):
        campaign_service.add_campaign_unit(campaign.id, mini_id)

    assert len(_units(campaign.id)) == len(campaign.units)


def test_aces_cannot_buy_an_unsupported_unit_type(client, minimal_force):
    campaign, _ = _setup(minimal_force)
    with session_scope() as session:
        row = session.get(Campaign, campaign.id)
        row.warchest_balance, row.mul_faction_id, row.mul_era_id = 9999, 29, 5
    data = json.loads(mul_bundle(mul_unit(UNIT, 'Proto', t=5)))
    data['unit_types'].append({'id': 5, 'name': 'ProtoMech'})
    mul_import_service.import_bundle(json.dumps(data))

    with pytest.raises(ValueError, match='Aces supports'):
        campaign_service.purchase_campaign_unit(campaign.id, UNIT, search_name='Warhammer')

    assert len(_units(campaign.id)) == len(campaign.units)


def test_unit_lost_after_selection_cannot_be_fielded(client, minimal_force):
    campaign, pilots = _setup(minimal_force)
    sortie, rows = _ready_sortie(campaign, pilots)
    with session_scope() as session:
        unit = session.get(CampaignUnit, rows[0].campaign_unit_id)
        unit.condition, unit.available = 'destroyed', False

    with pytest.raises(ValueError, match='no longer available'):
        contract_service.mark_sortie_fought(sortie.id)
    contract_service.reopen_sortie_planning(sortie.id)
    with pytest.raises(ValueError, match='no longer available'):
        contract_service.mark_sortie_ready(sortie.id)


def test_second_ready_sortie_waits_for_the_first(client, minimal_force):
    campaign, pilots = _setup(minimal_force)
    first, _ = _ready_sortie(campaign, pilots, 'one')
    second, _ = _ready_sortie(campaign, pilots, 'two')
    contract_service.mark_sortie_fought(first.id)

    with pytest.raises(ValueError, match='Finalize'):
        contract_service.mark_sortie_fought(second.id)


def test_pages_and_scripts_keep_the_deployment_prefix(client, minimal_force):
    campaign_id = _campaign(minimal_force)

    page = client.get(f'/campaigns/{campaign_id}/roster', environ_overrides={'SCRIPT_NAME': '/mechbay'})
    html = page.get_data(as_text=True)

    assert 'window.appUrl = (path) => "/mechbay" + path;' in html
    assert f'data-move-url="/mechbay/campaigns/{campaign_id}/roster/move"' in html


def test_scripts_have_no_unprefixed_addresses():
    root = Path(__file__).parent.parent / 'app'
    address = re.compile(r"""(?<!appUrl\()[`'"]/(campaigns|files|forces|miniatures|mul|sorties|lance-templates)\b""")
    sources = [*root.glob('static/js/*.js'), *root.glob('templates/**/*.html')]

    found = [f'{path.name}: {m.group(0)}' for path in sources for m in address.finditer(path.read_text('utf-8'))]

    assert not found


def test_navbar_reads_only_the_campaign_header(client, minimal_force):
    campaign_id = _campaign(minimal_force, is_active=True)

    summary = campaign_service.get_active_campaign_summary()

    assert summary is not None
    assert tuple(summary) == (campaign_id, 'Review', 'chaos')
    assert 'Loaded campaign: Review (Chaos)' in client.get('/about').get_data(as_text=True)
