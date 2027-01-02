from __future__ import annotations

import json

import pytest

from app.services import alpha_strike_service, force_service, mul_card_service, mul_service
from app.services.jeff_export_service import JeffExportError, export_jeff_force_zip

# Text of the stats block on the WHM-6R page, in the order the bookmarklet collects it.
TOKENS = [
    "Alpha Strike Stats",
    *["PV", "32", "Size", "3", "Move", '8"', "TMM", "1", "Armor", "5", "Struct", "6"],
    "DMG 3/3/2/0",
    "OV 1",
    "Brawler",
]
UNIT = "26EAC3W4PR"


def _paste(unit_id: str = UNIT, tokens: list[str] = TOKENS) -> str:
    return json.dumps({"uid": unit_id, "tokens": tokens})


def _assign(force_id: int) -> int:
    alpha_strike_service.enable_alpha_strike(force_id, mul_faction_id=29, mul_era_id=5)
    fm_id = force_service.get_force_by_id(force_id).lances[0].miniatures[0].id
    alpha_strike_service.assign_variant(force_id, fm_id, UNIT, search_name="Warhammer")
    return fm_id


def test_parse_stats_reads_the_page_block():
    stats = mul_card_service.parse_stats(TOKENS, "Brawler")

    assert stats["BFSize"] == 3
    assert stats["BFMove"] == '8"'
    assert stats["BFArmor"] == 5
    assert stats["BFStructure"] == 6
    assert stats["BFOverheat"] == 1
    assert [stats[f"BFDamage{r}"] for r in ("Short", "Medium", "Long", "Extreme")] == [3, 3, 2, 0]
    assert "BFAbilities" not in stats


def test_parse_stats_reads_specials_and_minimal_damage():
    stats = mul_card_service.parse_stats([*TOKENS[:13], "DMG 1/1/0*", "AC2/2/-", "ENE"])

    assert stats["BFAbilities"] == "AC2/2/-,ENE"
    assert stats["BFDamageLongMin"] is True


def test_parse_stats_rejects_an_incomplete_block():
    with pytest.raises(ValueError, match="missing"):
        mul_card_service.parse_stats(["PV", "32"])


@pytest.mark.parametrize("text", ["", "hello", "[]", '{"uid": "x y", "tokens": []}'])
def test_save_rejects_other_text(mul_data, text):
    with pytest.raises(ValueError, match="bookmarklet"):
        mul_card_service.save_from_paste(text)


def test_save_rejects_stats_for_another_unit(mul_data):
    with pytest.raises(ValueError, match="different unit"):
        mul_card_service.save_from_paste(_paste(), expected_unit_id="Q18VJ9QE1H")


def test_saved_stats_are_reused_and_fill_assigned_units(mul_data, minimal_force):
    fm_id = _assign(minimal_force)
    assert [c.unit_id for c in mul_card_service.missing_cards()] == [UNIT]

    saved = mul_card_service.save_from_paste(_paste())

    assert saved.warning is None
    assert mul_card_service.missing_cards() == []
    assignment = alpha_strike_service.get_assignments_for_force(minimal_force)[fm_id]
    assert json.loads(assignment.mul_snapshot_json)["BFSize"] == 3
    assert mul_service.get_unit_snapshot(UNIT)["BFArmor"] == 5


def test_save_warns_when_expected_specials_are_absent(mul_data):
    saved = mul_card_service.save_from_paste(_paste("Q18VJ9QE1H"))

    assert "ENE" in saved.warning
    assert mul_service.get_unit_snapshot("Q18VJ9QE1H")["BFAbilities"] == "ENE"


def test_jeff_export_refuses_units_without_card_stats(mul_data, minimal_force):
    alpha_strike_service.enable_alpha_strike(minimal_force, mul_faction_id=29, mul_era_id=5)
    for lance in force_service.get_force_by_id(minimal_force).lances:
        for fm in lance.miniatures:
            alpha_strike_service.assign_variant(minimal_force, fm.id, UNIT, search_name="War")

    with pytest.raises(JeffExportError, match="Add card stats"):
        export_jeff_force_zip(minimal_force)


def test_card_stats_route(client, mul_data):
    bad = client.post("/mul/card-stats", json={"paste": "nope"})
    good = client.post("/mul/card-stats", json={"paste": _paste(), "unit_id": UNIT})

    assert (bad.status_code, bad.get_json()["success"]) == (400, False)
    assert good.get_json()["data"]["unit_id"] == UNIT


def test_mul_data_page_and_import_route(client):
    import io

    from tests.conftest import mul_bundle, mul_unit

    page = client.get("/mul/")
    upload = io.BytesIO(mul_bundle(mul_unit(UNIT, "WHM-6R")).encode())
    resp = client.post(
        "/mul/import", data={"data_file": (upload, "mul-data.json")}, follow_redirects=True
    )

    assert "javascript:" in page.get_data(as_text=True)
    assert "Imported 1 units" in resp.get_data(as_text=True)


MANUAL = {
    "size": "3",
    "move": "8",
    "armor": "5",
    "structure": "6",
    "short": "3",
    "medium": "3",
    "long": "0*",
    "abilities": "ENE, CASE",
}


def test_manual_entry_is_cached_and_can_be_corrected(mul_data, minimal_force):
    fm_id = _assign(minimal_force)

    def assigned() -> dict:
        row = alpha_strike_service.get_assignments_for_force(minimal_force)[fm_id]
        return json.loads(row.mul_snapshot_json)

    mul_card_service.save_manual(UNIT, MANUAL)
    assert (assigned()["BFMove"], assigned()["BFArmor"]) == ('8"', 5)
    assert assigned()["BFDamageLongMin"] is True
    assert assigned()["BFAbilities"] == "ENE,CASE"
    assert mul_card_service.form_values(UNIT)["long"] == "0*"

    mul_card_service.save_manual(UNIT, {**MANUAL, "armor": "7", "abilities": ""})

    assert assigned()["BFArmor"] == 7
    assert not assigned()["BFAbilities"]
    assert mul_service.get_unit_snapshot(UNIT)["BFArmor"] == 7
    assert [c.unit_id for c in mul_card_service.saved_cards()] == [UNIT]


@pytest.mark.parametrize(
    "change", [{"size": ""}, {"armor": "x"}, {"move": ""}, {"short": ""}, {"long": "a"}]
)
def test_manual_entry_rejects_bad_values(mul_data, change):
    with pytest.raises(ValueError):
        mul_card_service.save_manual(UNIT, {**MANUAL, **change})


def test_manual_card_stats_route(client, mul_data):
    url = f"/mul/card-stats/{UNIT}"
    page = client.get(url)
    bad = client.post(url, json={**MANUAL, "size": ""})
    good = client.post(url, data=MANUAL, follow_redirects=True)

    assert page.status_code == 200
    assert (bad.status_code, bad.get_json()["success"]) == (400, False)
    assert "Saved card stats" in good.get_data(as_text=True)
    assert client.post("/mul/card-stats/NOPE", json=MANUAL).status_code == 404
