"""Replacing the inventory must not silently lose campaigns; names must not become script."""

from __future__ import annotations

import json
from html.parser import HTMLParser
from io import BytesIO

import pytest

from app.services import (
    campaign_file_service,
    campaign_service,
    document_service,
    force_service,
    inventory_project_service,
    session_restore_service,
)

AJAX = {'X-Requested-With': 'XMLHttpRequest'}


def _campaign(force_id: int, name: str = 'Iron Company') -> int:
    return campaign_service.create_campaign_from_force(force_id, name, starting_bt_year=3025, starting_bt_month=1).id


def _backups(directory) -> list[str]:
    folder = directory / campaign_file_service.CAMPAIGN_BACKUP_DIR
    return [json.loads(path.read_text(encoding='utf-8'))['campaign_name'] for path in folder.glob('*.mbcampaign')]


def _upload(client, **form):
    project = json.dumps(inventory_project_service.build_project_data()).encode()
    return client.post('/files/upload/inventory', data={'file': (BytesIO(project), 'x.mechbay'), **form}, headers=AJAX)


@pytest.mark.parametrize('url', ['/files/inventory/new', '/files/inventory/open'])
def test_replacing_warns_about_campaigns_even_when_saved(client, minimal_force, url):
    _campaign(minimal_force)
    document_service.clear_inventory_dirty()

    body = client.post(url, json={'path': 'unused.mechbay'}, headers=AJAX).get_json()

    assert body['needs_confirm'] is True
    assert 'Iron Company' in body['confirm_message']
    assert len(campaign_service.get_all_campaigns()) == 1


def test_upload_warns_then_backs_up_before_deleting(client, minimal_force, isolated_data_dir):
    _campaign(minimal_force)
    document_service.clear_inventory_dirty()

    refused = _upload(client)
    assert refused.get_json()['needs_confirm'] is True
    assert len(campaign_service.get_all_campaigns()) == 1

    accepted = _upload(client, confirm='1')

    assert accepted.status_code == 200
    assert 'backed up' in accepted.get_json()['message']
    assert campaign_service.get_all_campaigns() == []
    assert _backups(isolated_data_dir) == ['Iron Company']


def test_nothing_is_deleted_when_the_backup_fails(client, minimal_force, monkeypatch):
    _campaign(minimal_force)

    def fail():
        raise OSError('disk full')

    monkeypatch.setattr(campaign_file_service, 'backup_all_campaigns', fail)

    resp = client.post('/files/inventory/new', json={'confirm': '1'}, headers=AJAX)

    assert resp.status_code == 400
    assert len(campaign_service.get_all_campaigns()) == 1
    assert force_service.get_all_forces()


def test_startup_does_not_reload_over_campaigns(client, minimal_force, tmp_path):
    _campaign(minimal_force)
    project = tmp_path / 'linked.mechbay'
    inventory_project_service.save_project_to_path(project)
    # An empty inventory with campaigns left must not be treated as an empty database.
    from app.extensions import session_scope
    from app.models.miniature import Miniature

    force_service.delete_all_forces()
    with session_scope() as session:
        session.query(Miniature).delete()
    document_service.set_inventory_path(str(project))

    result = session_restore_service.restore_session()

    assert result['inventory_restored'] is False
    assert len(campaign_service.get_all_campaigns()) == 1


class _Handlers(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.found += [value for name, value in attrs if name.startswith('on') and value]


def _handler(page: str, marker: str) -> str:
    parser = _Handlers()
    parser.feed(page)
    return next(value for value in parser.found if marker in value)


HOSTILE = "x'), alert(1), ('\"<b>"


def test_lance_name_stays_a_string_in_the_delete_confirmation(client, minimal_force):
    campaign_id = _campaign(minimal_force)
    campaign_service.add_campaign_lance(campaign_id, HOSTILE)

    page = client.get(f'/campaigns/{campaign_id}/roster').get_data(as_text=True)
    handler = _handler(page, 'empty lance x')

    # The whole argument is one string literal containing the name as typed.
    argument = handler.removeprefix('return confirm(').removesuffix(');')
    assert json.loads(argument) == f'Delete the empty lance {HOSTILE}?'


def test_force_name_stays_a_string_in_the_rename_handler(client):
    force = force_service.create_force(HOSTILE)

    page = client.get('/forces').get_data(as_text=True)
    handler = _handler(page, 'renameForce')

    argument = handler.split(f'renameForce({force.id}, ', 1)[1].removesuffix(')')
    assert json.loads(argument) == HOSTILE
