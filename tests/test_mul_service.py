from __future__ import annotations

import pytest

from app.services import mul_service
from app.services.mul_import_service import import_bundle
from tests.conftest import mul_bundle, mul_unit


def test_reference_data_loads():
    factions = mul_service.get_factions()
    eras = mul_service.get_eras()
    assert any(f["name"] == "Federated Suns" for f in factions)
    assert any(e["name"] == "Jihad" for e in eras)


@pytest.mark.parametrize(
    ("old_name", "new_name"),
    [
        ("Late Succession War - Renaissance", "Late Succession War – Renaissance"),
        ("Early Succession Wars", "Early Succession War"),
        ("Jihad", "Jihad"),
    ],
)
def test_find_by_name_accepts_old_era_names(old_name, new_name):
    assert mul_service.find_by_name(mul_service.get_eras(), old_name)["name"] == new_name


@pytest.mark.parametrize(
    ("old_name", "new_name"),
    [
        ("Free Worlds League (Duchy of Andurien)", "Duchy of Andurien (FWL)"),
        ("Clan Hell&#39;s Horses", "Clan Hell's Horses"),
    ],
)
def test_find_by_name_accepts_old_faction_names(old_name, new_name):
    found = mul_service.find_by_name(mul_service.get_factions(), old_name)
    assert found["name"] == new_name


def test_map_miniature_type_to_mul():
    assert mul_service.map_miniature_type_to_mul("Mech") == 1
    assert mul_service.map_miniature_type_to_mul("Vehicle") == 4
    assert mul_service.map_miniature_type_to_mul("Unknown Type") is None


def test_search_filters_by_name_faction_era_and_type(mul_data):
    found = mul_service.search_variants("warham", faction_id=29, era_id=5, unit_type_id=1)

    assert [u["variant"] for u in found] == ["WHM-6R", "WHM-7A"]
    assert found[0]["id"] == "26EAC3W4PR"
    assert found[0]["has_stats"] is False
    assert found[0]["mul_url"] == "https://masterunitlist.battletech.com/u/26EAC3W4PR"
    assert mul_service.search_variants("warham", faction_id=34, era_id=5) == []
    assert mul_service.search_variants("warham", faction_id=29, era_id=13) == []
    assert mul_service.search_variants("warham", faction_id=29, era_id=5, unit_type_id=4) == []


def test_search_without_imported_data_says_so(app):
    with pytest.raises(RuntimeError, match="MUL Data page"):
        mul_service.search_variants("Warhammer", faction_id=29, era_id=5)


def test_availability_is_unknown_without_imported_data(app):
    assert mul_service.chassis_has_variants("Warhammer", faction_id=29, era_id=5) is None


def test_reimport_replaces_the_unit_list(mul_data):
    result = import_bundle(mul_bundle(mul_unit("AAAAAAAAAA", "WHM-9D")))

    assert result.units == 1
    found = mul_service.search_variants("Warhammer", faction_id=29, era_id=5)
    assert [u["variant"] for u in found] == ["WHM-9D"]


@pytest.mark.parametrize("content", ["not json", "{}", "[]"])
def test_import_rejects_other_files(app, content):
    with pytest.raises(ValueError, match="not a Master Unit List"):
        import_bundle(content)


def test_tmm_from_move():
    assert mul_service.tmm_from_move('4"') == 0
    assert mul_service.tmm_from_move('8"') == 1
    assert mul_service.tmm_from_move('10"/6"j') == 2
    assert mul_service.tmm_from_move('16"j') == 3
    assert mul_service.tmm_from_move('20"') == 4
    assert mul_service.tmm_from_move(None) is None


def test_card_from_raw_derives_tmm_when_missing():
    card = mul_service.card_from_raw({"Id": 7495, "BFMove": '16"j', "BFTMM": 0})

    assert card["bf_tmm"] == 3
    assert card["mul_url"] is None  # numeric ids belong to the retired site
