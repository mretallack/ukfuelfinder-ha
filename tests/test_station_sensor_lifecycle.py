"""Station sensor lifecycle: creation, de-duplication, removal and re-creation.

The per-station sensors are made by the sensor platform, which keeps a private
set of the sensors it has already made. The coordinator is what removes a
station's device, once the station has been missing from two updates in a row.
The two halves never speak, and that is issue #41: a station removed while it
was out of range is never given its sensors back when it returns, because the
platform still counts those sensors as made. Reloading the entry empties that
set, which is why the reporter found a reload brought the sensors back.

These tests run the whole integration -- config entry, coordinator and sensor
platform -- so the devices and entities asserted on are the real ones Home
Assistant made, not stand-ins.

The tests named ``..._gets_its_sensors_back`` fail until #41 is fixed. They are
the reproduction, and they are meant to fail on the branch that adds them.

The last two tests cover issue #44: acting on a removal once instead of on
every update, so a station that has come back is not re-made over and over.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ukfuelfinder.const import DOMAIN

STATION_A = "station-a"
STATION_B = "station-b"


def _station(station_id: str, name: str, prices: dict[str, float], distance: float = 1.5):
    """Return the ``(distance, station_info)`` and ``pfs`` pair a search hands back."""
    location = MagicMock()
    location.address_line_1 = "1 Test Road"
    location.city = "Testville"
    location.postcode = "TE1 1ST"
    location.latitude = 51.5074
    location.longitude = -0.1278

    station_info = MagicMock()
    station_info.node_id = station_id
    station_info.trading_name = name
    station_info.brand_name = "TestBrand"
    station_info.location = location
    station_info.public_phone_number = "01234567890"

    pfs = MagicMock()
    pfs.node_id = station_id
    pfs.fuel_prices = []
    for fuel_type, price in prices.items():
        fuel_price = MagicMock()
        fuel_price.fuel_type = fuel_type
        fuel_price.price = price
        pfs.fuel_prices.append(fuel_price)

    return (distance, station_info), pfs


def _serve(client: MagicMock, *stations) -> None:
    """Make the mocked API return exactly these stations."""
    client.search_by_location.return_value = [item for item, _ in stations]
    client.get_all_pfs_prices.return_value = [pfs for _, pfs in stations]


def _entry(**overrides) -> MockConfigEntry:
    """Build the config entry the config flow creates."""
    data = {
        "client_id": "test_id",
        "client_secret": "test_secret",
        "environment": "test",
        "latitude": 51.5074,
        "longitude": -0.1278,
        "radius": 5.0,
        "update_interval": 30,
        "fuel_types": ["e10", "b7"],
        # v1.6.0+ entries carry this, and it is what scopes the entity and
        # device IDs to the config entry.
        "location_source": "static",
    }
    data.update(overrides)
    return MockConfigEntry(domain=DOMAIN, data=data)


@pytest.fixture
def client():
    """The mocked API client, pooled and shared by the entry under test."""
    with patch("ukfuelfinder.FuelFinderClient") as mock:
        api = mock.return_value
        api.search_by_location.return_value = []
        api.get_all_pfs_prices.return_value = []
        yield api


async def _start(hass, entry: MockConfigEntry) -> None:
    """Add the entry and set the integration up, as Home Assistant would."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _refresh(hass, entry: MockConfigEntry) -> None:
    """Run one coordinator update."""
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def _sensors(hass, entry: MockConfigEntry, prefix: str) -> dict[str, str]:
    """Return ``{fuel_type: entity_id}`` for the sensors whose unique id matches."""
    registry = er.async_get(hass)
    full = f"{entry.entry_id}_{prefix}_"
    return {
        entity.unique_id[len(full) :]: entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.unique_id.startswith(full)
    }


def _station_sensors(hass, entry: MockConfigEntry, station_id: str) -> dict[str, str]:
    """Return ``{fuel_type: entity_id}`` for one station's sensors."""
    return _sensors(hass, entry, station_id)


def _cheapest_sensors(hass, entry: MockConfigEntry) -> dict[str, str]:
    """Return ``{fuel_type: entity_id}`` for the cheapest sensors."""
    return _sensors(hass, entry, "cheapest")


def _station_device(hass, entry: MockConfigEntry, station_id: str):
    """Return the station's device registry entry, or None."""
    registry = dr.async_get(hass)
    return registry.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_{station_id}")})


# ── Making the sensors ──


async def test_each_priced_fuel_type_gets_a_station_sensor(hass, client):
    """A station in range gets one sensor per priced fuel type it sells."""
    entry = _entry()
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)

    sensors = _station_sensors(hass, entry, STATION_A)
    assert sorted(sensors) == ["b7", "e10"]
    assert hass.states.get(sensors["e10"]).state == "1.459"
    assert hass.states.get(sensors["b7"]).state == "1.559"


async def test_a_station_found_later_gets_sensors(hass, client):
    """A station that turns up on a later update still gets its sensors."""
    entry = _entry()
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9}))

    await _start(hass, entry)
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]
    assert _station_sensors(hass, entry, STATION_B) == {}

    _serve(
        client,
        _station(STATION_A, "Station A", {"E10": 145.9}),
        _station(STATION_B, "Station B", {"E10": 149.9}),
    )
    await _refresh(hass, entry)

    assert sorted(_station_sensors(hass, entry, STATION_B)) == ["e10"]
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]


async def test_sensors_are_not_made_twice_on_later_updates(hass, client):
    """Repeated updates keep one sensor per station and fuel type."""
    entry = _entry()
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)
    before = _station_sensors(hass, entry, STATION_A)

    for _ in range(3):
        await _refresh(hass, entry)

    assert _station_sensors(hass, entry, STATION_A) == before


async def test_only_the_selected_fuel_types_get_sensors(hass, client):
    """A fuel type that is not selected gets no station sensor and no cheapest one."""
    entry = _entry(fuel_types=["e10"])
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)

    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]
    assert sorted(_cheapest_sensors(hass, entry)) == ["e10"]


async def test_cheapest_sensors_are_made_once_per_fuel_type(hass, client):
    """The cheapest sensors are one per selected fuel type, however often we update."""
    entry = _entry()
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)
    for _ in range(3):
        await _refresh(hass, entry)

    cheapest = _cheapest_sensors(hass, entry)
    assert sorted(cheapest) == ["b7", "e10"]
    assert hass.states.get(cheapest["e10"]).state == "1.459"


# ── A station that goes out of range ──


async def test_a_station_out_of_range_is_removed_after_two_missed_updates(hass, client):
    """Issue #41 context: two updates without a station takes its device away."""
    entry = _entry()
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)
    assert _station_device(hass, entry, STATION_A) is not None

    # The station is no longer in the search results: one missed update, still
    # inside the grace period.
    _serve(client)
    await _refresh(hass, entry)
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["b7", "e10"]

    # A second missed update completes the grace period and the device goes,
    # taking the station's sensors with it.
    await _refresh(hass, entry)
    assert _station_sensors(hass, entry, STATION_A) == {}
    assert _station_device(hass, entry, STATION_A) is None


async def test_the_cheapest_sensors_survive_a_station_leaving(hass, client):
    """The cheapest sensors belong to their own device, so they stay put."""
    entry = _entry(fuel_types=["e10"])
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9}))

    await _start(hass, entry)
    _serve(client)
    await _refresh(hass, entry)
    await _refresh(hass, entry)

    assert _station_sensors(hass, entry, STATION_A) == {}
    assert sorted(_cheapest_sensors(hass, entry)) == ["e10"]


# ── A station that comes back (issue #41) ──


async def test_a_station_that_returns_gets_its_sensors_back(hass, client):
    """Issue #41: a station coming back into range must get its sensors back.

    The station is removed while it is out of range, then found again. The
    sensor platform has to make its sensors a second time. It does not today:
    it still counts them as made, so they stay missing until the entry is
    reloaded.
    """
    entry = _entry(fuel_types=["e10", "b7"])
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)

    _serve(client)
    await _refresh(hass, entry)
    await _refresh(hass, entry)
    assert _station_sensors(hass, entry, STATION_A) == {}

    # Back in range.
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))
    await _refresh(hass, entry)

    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["b7", "e10"]


async def test_every_station_gets_its_sensors_back_after_being_away(hass, client):
    """Issue #41 as reported: drive away, then come back, and the sensors return.

    The reporter keeps several stations in range at once, loses all of them for
    a few hours, and comes home to find none of them have sensors. Every one of
    them has to come back, not just the last one seen.
    """
    entry = _entry(fuel_types=["e10"])
    near_home = [
        _station(STATION_A, "Station A", {"E10": 145.9}),
        _station(STATION_B, "Station B", {"E10": 149.9}),
    ]
    _serve(client, *near_home)

    await _start(hass, entry)
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]
    assert sorted(_station_sensors(hass, entry, STATION_B)) == ["e10"]

    # Far away: nothing in range, for two updates.
    _serve(client)
    await _refresh(hass, entry)
    await _refresh(hass, entry)
    assert _station_sensors(hass, entry, STATION_A) == {}
    assert _station_sensors(hass, entry, STATION_B) == {}

    # Home again.
    _serve(client, *near_home)
    await _refresh(hass, entry)

    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]
    assert sorted(_station_sensors(hass, entry, STATION_B)) == ["e10"]


async def test_reloading_the_entry_brings_the_sensors_back(hass, client):
    """Issue #41 workaround: a reload clears the platform's set, so the sensors return."""
    entry = _entry(fuel_types=["e10"])
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9}))

    await _start(hass, entry)
    _serve(client)
    await _refresh(hass, entry)
    await _refresh(hass, entry)
    assert _station_sensors(hass, entry, STATION_A) == {}

    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9}))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]


# ── A removal must be acted on once, not on every update (issue #44) ──


async def test_a_returning_station_is_only_given_sensors_once(hass, client, caplog):
    """Issue #44: the coordinator's removal list must be read once, then cleared.

    The #41 fix has the coordinator record the stations whose device it removed
    and the platform forget those stations. The record was never cleared, so from
    the moment a station came back the platform forgot it again on every update
    and tried to make its sensors again. Home Assistant refused each duplicate and
    logged an error, once per station per update, which filled the reporter's log.
    """
    entry = _entry(fuel_types=["e10", "b7"])
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))

    await _start(hass, entry)
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["b7", "e10"]

    # Out of range for two updates: the device goes, and its sensors with it.
    _serve(client)
    await _refresh(hass, entry)
    await _refresh(hass, entry)
    assert _station_sensors(hass, entry, STATION_A) == {}

    # Back in range, then three more updates with it still in range.
    _serve(client, _station(STATION_A, "Station A", {"E10": 145.9, "B7": 155.9}))
    with caplog.at_level(logging.ERROR):
        await _refresh(hass, entry)
        assert sorted(_station_sensors(hass, entry, STATION_A)) == ["b7", "e10"]
        await _refresh(hass, entry)
        await _refresh(hass, entry)

    assert "does not generate unique IDs" not in caplog.text
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["b7", "e10"]
    assert not hass.data[DOMAIN][entry.entry_id].removed_stations


async def test_a_station_removed_twice_still_gets_its_sensors_back_each_time(hass, client, caplog):
    """The one-shot record must still fire on a second removal.

    Clearing the record after it is read must not lose a later removal, or #41
    would come back for any station that goes away a second time.
    """
    entry = _entry(fuel_types=["e10"])
    home = _station(STATION_A, "Station A", {"E10": 145.9})
    _serve(client, home)

    await _start(hass, entry)
    assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]

    for _ in range(2):
        # Away for two updates, then home again.
        _serve(client)
        await _refresh(hass, entry)
        await _refresh(hass, entry)
        assert _station_sensors(hass, entry, STATION_A) == {}
        assert _station_device(hass, entry, STATION_A) is None

        _serve(client, home)
        await _refresh(hass, entry)
        assert sorted(_station_sensors(hass, entry, STATION_A)) == ["e10"]

    with caplog.at_level(logging.ERROR):
        await _refresh(hass, entry)

    assert "does not generate unique IDs" not in caplog.text
