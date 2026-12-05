"""Tests for keeping the last known good prices (issues #34 and #35).

Issue #35: a failed refresh made every price sensor go ``unavailable`` and threw
away a price that was correct a minute earlier. Issue #34 reported the same
symptom from the other side - an entry whose sensors alternated between
available and unavailable during a run of HTTP 403s.

These tests cover the new behaviour: the last good values stay on show, marked
stale, until too many refreshes in a row have failed.

Run:

    PYTHONPATH=. venv/bin/python -m pytest tests/test_stale_data.py -v
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ukfuelfinder.const import DOMAIN, MAX_STALE_REFRESHES
from custom_components.ukfuelfinder.coordinator import UKFuelFinderCoordinator
from custom_components.ukfuelfinder.sensor import (
    UKFuelFinderCheapestSensor,
    UKFuelFinderSensor,
)

ENTRY_DATA = {
    "client_id": "test_id",
    "client_secret": "test_secret",
    "environment": "test",
    "latitude": 51.5074,
    "longitude": -0.1278,
    "radius": 5.0,
    "update_interval": 30,
}


@pytest.fixture
def station_fixture():
    """Return (nearby stations, prices) shaped like the library returns them."""
    location = MagicMock()
    location.latitude = 51.5074
    location.longitude = -0.1278
    location.address_line_1 = "123 Test St"
    location.city = "London"
    location.postcode = "SW1A 1AA"

    station_info = MagicMock()
    station_info.node_id = "12345"
    station_info.trading_name = "Test Station"
    station_info.brand_name = "TestBrand"
    station_info.public_phone_number = "01234567890"
    station_info.location = location

    fuel_price = MagicMock()
    fuel_price.fuel_type = "Unleaded"
    fuel_price.price = 145.9
    fuel_price.price_last_updated = None

    pfs = MagicMock()
    pfs.node_id = "12345"
    pfs.fuel_prices = [fuel_price]

    return [(2.5, station_info)], [pfs]


async def _refresh(coordinator: UKFuelFinderCoordinator) -> None:
    """Run one refresh, mirroring what the coordinator does after the fetch.

    ``_async_update_data`` is called directly (rather than ``async_refresh``) so
    no refresh timer is left behind for the test harness to trip over. The
    listener hook is called by hand because that is what
    ``DataUpdateCoordinator._async_refresh`` does around the fetch.
    """
    try:
        coordinator.data = await coordinator._async_update_data()
        coordinator.last_update_success = True
    except UpdateFailed:
        coordinator.last_update_success = False
    coordinator._async_refresh_finished()


def _make_coordinator(hass) -> UKFuelFinderCoordinator:
    """Build a coordinator against a stand-in client."""
    coordinator = UKFuelFinderCoordinator(hass, dict(ENTRY_DATA))
    coordinator.config_entry = None
    return coordinator


def _make_station_sensor(coordinator, station_id="12345", fuel_type="unleaded"):
    """Build a station sensor reading from the coordinator's data."""
    station_data = coordinator.data["stations"][station_id]
    entry = MockConfigEntry(domain=DOMAIN, data={})
    return UKFuelFinderSensor(coordinator, station_id, fuel_type, station_data, entry)


def _make_cheapest_sensor(coordinator, fuel_type="unleaded"):
    """Build a cheapest-price sensor reading from the coordinator's data."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    return UKFuelFinderCheapestSensor(coordinator, fuel_type, entry)


async def test_first_refresh_failure_leaves_sensors_unavailable(hass, station_fixture):
    """With no data at all, there is nothing to keep and the sensor is off."""
    _, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

    assert coordinator.data is None
    assert coordinator.data_is_stale is False
    assert coordinator.last_successful_update is None


async def test_failed_refresh_keeps_the_last_known_price(hass, station_fixture):
    """After one good refresh, a failure must leave the price on show."""
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)
        good_data = coordinator.data
        assert coordinator.data_is_stale is False
        assert coordinator.last_successful_update is not None

        # The API starts failing.
        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        await _refresh(coordinator)

    assert coordinator.last_update_success is False
    assert coordinator.data == good_data, "the old data must still be served"
    assert coordinator.data_is_stale is True

    sensor = _make_station_sensor(coordinator)
    assert sensor.available is True
    assert sensor.native_value == 1.459

    attrs = sensor.extra_state_attributes
    assert attrs["price_pence"] == 145.9
    assert attrs["data_stale"] is True
    assert attrs["data_last_updated"] is not None


async def test_cheapest_sensor_keeps_the_last_known_price(hass, station_fixture):
    """The cheapest sensor keeps its value through a failure too."""
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        await _refresh(coordinator)

    sensor = _make_cheapest_sensor(coordinator)
    assert sensor.available is True
    assert sensor.native_value == 1.459
    assert sensor.extra_state_attributes["data_stale"] is True


async def test_recovery_clears_the_stale_marker(hass, station_fixture):
    """One good refresh after a failure clears the marker."""
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        await _refresh(coordinator)
        assert coordinator.data_is_stale is True

        client.search_by_location = lambda *args, **kwargs: nearby
        await _refresh(coordinator)

    assert coordinator.data_is_stale is False
    assert coordinator.consecutive_failures == 0
    assert _make_station_sensor(coordinator).extra_state_attributes["data_stale"] is False


async def test_sensor_goes_unavailable_after_too_many_failures(hass, station_fixture):
    """Stale data is served for a while, then the sensor gives up."""
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))

        for _ in range(MAX_STALE_REFRESHES):
            await _refresh(coordinator)

        # Still inside the tolerance: stale, but still showing a price.
        assert coordinator.stale_tolerance_exceeded is False
        assert _make_station_sensor(coordinator).available is True

        await _refresh(coordinator)

    assert coordinator.consecutive_failures == MAX_STALE_REFRESHES + 1
    assert coordinator.stale_tolerance_exceeded is True
    assert _make_station_sensor(coordinator).available is False
    assert _make_cheapest_sensor(coordinator).available is False


async def test_every_failed_refresh_reaches_the_entities(hass, station_fixture):
    """Each failure in the run must notify the entities, not just the first.

    Home Assistant only calls the listeners when the success flag flips or the
    data changes, so without the coordinator's own hook the second and later
    failures would be silent and a sensor would keep a stale price for ever
    instead of going unavailable once the tolerance is spent.
    """
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

        seen: list[int] = []
        coordinator.async_add_listener(lambda: seen.append(coordinator.consecutive_failures))

        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        for _ in range(MAX_STALE_REFRESHES + 1):
            await _refresh(coordinator)

    assert seen == list(range(1, MAX_STALE_REFRESHES + 2))


async def test_a_timeout_counts_as_a_failed_refresh(hass, station_fixture):
    """A timeout is a failed refresh, so the data becomes stale."""
    nearby, prices = station_fixture

    with patch("ukfuelfinder.FuelFinderClient") as mock_client:
        client = mock_client.return_value
        client.search_by_location = lambda *args, **kwargs: nearby
        client.get_all_pfs_prices = lambda: prices

        coordinator = _make_coordinator(hass)
        await _refresh(coordinator)

        client.search_by_location = MagicMock(side_effect=TimeoutError("timed out"))
        with pytest.raises(TimeoutError):
            await coordinator._async_update_data()

    assert coordinator.consecutive_failures == 1
    assert coordinator.data_is_stale is True
