from __future__ import annotations

import pytest

from app.services import mul_fetch_service, mul_service
from tests.conftest import mul_bundle, mul_unit

UNIT = "26EAC3W4PR"
TOKENS = [
    "Alpha Strike Stats",
    *["PV", "32", "Size", "3", "Move", '8"', "TMM", "1", "Armor", "5", "Struct", "6"],
    "DMG 3/3/2/0",
    "OV 1",
    "Brawler",
]


@pytest.fixture()
def opened(monkeypatch):
    """Replace the browser, and record the pages it would have opened."""
    urls: list[str] = []

    def read_page(url: str) -> list[str]:
        urls.append(url)
        return TOKENS

    monkeypatch.setattr(mul_fetch_service, "is_available", lambda: True)
    monkeypatch.setattr(mul_fetch_service, "_read_page", read_page)
    return urls


def test_fetch_saves_the_stats_of_the_unit_page(mul_data, opened):
    mul_fetch_service.fetch_card_stats(UNIT)

    assert opened == [f"https://masterunitlist.battletech.com/u/{UNIT}"]
    assert mul_service.get_unit_snapshot(UNIT)["BFArmor"] == 5


def test_fetch_opens_no_page_for_an_unknown_unit(mul_data, opened):
    with pytest.raises(ValueError):
        mul_fetch_service.fetch_card_stats("NOPE")

    assert opened == []


def test_fetch_route(client, mul_data, opened):
    resp = client.post(f"/mul/card-stats/{UNIT}/fetch", json={})

    assert (resp.status_code, resp.get_json()["success"]) == (200, True)


def test_fetch_route_reports_a_running_fetch(client, mul_data, opened):
    with mul_fetch_service._one_at_a_time:
        resp = client.post(f"/mul/card-stats/{UNIT}/fetch", json={})

    assert (resp.status_code, resp.get_json()["success"]) == (409, False)
    assert opened == []


def test_fetch_route_reports_a_failed_read(client, mul_data, opened, monkeypatch):
    def fail(url: str) -> list[str]:
        raise RuntimeError("Could not read the stats from the MUL")

    monkeypatch.setattr(mul_fetch_service, "_read_page", fail)

    resp = client.post(f"/mul/card-stats/{UNIT}/fetch", json={})

    assert resp.status_code == 400
    assert "Could not read" in resp.get_json()["error"]
    # The lock is released, so the user can try again.
    assert not mul_fetch_service._one_at_a_time.locked()


def test_update_route_imports_the_downloaded_list(client, mul_data, opened, monkeypatch):
    bundle = mul_bundle(mul_unit("NEWUNIT001", "WHM-7M"))
    monkeypatch.setattr(mul_fetch_service, "_read_unit_list", lambda: bundle)

    resp = client.post("/mul/update-units", json={})

    assert resp.get_json()["data"] == {"units": 1}
    assert mul_service.get_unit_snapshot("NEWUNIT001")["Variant"] == "WHM-7M"


def test_update_route_keeps_the_list_when_the_download_is_bad(
    client, mul_data, opened, monkeypatch
):
    monkeypatch.setattr(mul_fetch_service, "_read_unit_list", lambda: "{}")

    resp = client.post("/mul/update-units", json={})

    assert resp.status_code == 400
    assert mul_service.get_unit_snapshot(UNIT)["Variant"] == "WHM-6R"
