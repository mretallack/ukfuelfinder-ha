"""End-to-end tests for the shared download (issues #33 and #34).

The unit tests replace ``FuelFinderClient`` with a mock, so they can only show
that the *plugin* asks one client to fetch. They cannot show that the download
itself happens once, because that deduplication lives inside the library's cache.

These tests run the real ``ukfuelfinder`` library with only the HTTP layer
stubbed, so they count the actual requests that leave the process. Two entries on
one set of credentials must produce one token request and one download of each
national dataset, not two.

Note: ``config_entries.async_setup`` on the first entry sets up the whole
component, which loads every entry of the domain. That mirrors Home Assistant
start-up, so the tests add their entries and then start the component once.

Run:

    PYTHONPATH=. venv/bin/python -m pytest tests/test_shared_download_e2e.py -v
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import requests
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ukfuelfinder.client_pool import CLIENT_POOL_KEY, client_key
from custom_components.ukfuelfinder.const import DOMAIN, FUEL_TYPES, MAX_STALE_REFRESHES

# One station, close enough to be inside every entry's search radius.
FORECOURTS = [
    {
        "node_id": "station-1",
        "trading_name": "Test Filling Station",
        "brand_name": "TestBrand",
        "public_phone_number": "01234567890",
        "is_supermarket_service_station": False,
        "is_motorway_service_station": False,
        "amenities": ["car_wash"],
        "opening_times": {},
        "fuel_types": ["E10"],
        "location": {
            "latitude": 51.5074,
            "longitude": -0.1278,
            "address_line_1": "1 Test Road",
            "city": "Testville",
            "postcode": "TE1 1ST",
        },
    }
]

PRICES = [
    {
        "node_id": "station-1",
        "trading_name": "Test Filling Station",
        "fuel_prices": [
            {
                "fuel_type": "E10",
                "price": "0145.9000",
                "price_last_updated": "2026-12-01T10:00:00+00:00",
            }
        ],
    }
]


class _FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, payload, status_code: int = 200, url: str = ""):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.url = url
        self.headers: dict[str, str] = {}
        self.elapsed = timedelta(seconds=0.1)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class _Recorder:
    """Records the HTTP calls the library makes, and can start failing."""

    def __init__(self) -> None:
        self.gets: list[tuple[str, tuple]] = []
        self.tokens = 0
        self.fail = False

    def request(self, method, url, **kwargs):
        self.gets.append((url, tuple(sorted((kwargs.get("params") or {}).items()))))
        if self.fail:
            raise requests.ConnectionError("Network is down")
        if url.endswith("/pfs/fuel-prices"):
            return _FakeResponse(PRICES, url=url)
        if url.endswith("/pfs"):
            return _FakeResponse(FORECOURTS, url=url)
        return _FakeResponse([], url=url)

    def post(self, url, **kwargs):
        self.tokens += 1
        if self.fail:
            raise requests.ConnectionError("Network is down")
        return _FakeResponse({"access_token": "token-1", "expires_in": 3600}, url=url)

    def gets_to(self, suffix: str) -> list[tuple[str, tuple]]:
        """Return the recorded GETs whose URL ends with ``suffix``."""
        return [call for call in self.gets if call[0].endswith(suffix)]


@contextmanager
def _patched_http(recorder: _Recorder):
    """Route the library's HTTP through the recorder."""
    with (
        patch.object(requests.Session, "request", side_effect=recorder.request),
        patch("requests.post", side_effect=recorder.post),
    ):
        yield recorder


def _entry(
    client_id: str = "test_id",
    latitude: float = 51.5074,
    longitude: float = -0.1278,
    title: str = "UK Fuel Finder",
) -> MockConfigEntry:
    """Build a config entry matching what the config flow creates."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        data={
            "client_id": client_id,
            "client_secret": "test_secret",
            "environment": "test",
            "latitude": latitude,
            "longitude": longitude,
            "radius": 5.0,
            "update_interval": 30,
            # v1.6.0+ entries carry this, and it is what scopes the entity IDs
            # to the config entry so two entries do not clash.
            "location_source": "static",
        },
    )


async def _start_component(hass, *entries) -> None:
    """Add the entries and start the domain, which loads all of them."""
    for entry in entries:
        entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entries[0].entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    for entry in entries:
        assert entry.state is ConfigEntryState.LOADED


def _station_sensor(hass, entry_id: str) -> str | None:
    """Return the entity id of the station's E10 sensor, if it exists."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry_id):
        if entity.unique_id.endswith("_station-1_e10"):
            return entity.entity_id
    return None


def _pooled_client(hass, entry):
    """Return the shared client the entry is using."""
    return hass.data[CLIENT_POOL_KEY][client_key(entry.data)]["client"]


def _expire_cache(hass, entry) -> None:
    """Drop the shared client's cached responses.

    The library caches by *real* wall-clock time, so moving the mocked clock on
    to fire the refresh timer does not age it: without this the refresh would
    read the cache, succeed, and never touch the network. Clearing it models the
    moment the cache TTL (15 minutes for prices) has passed and the next poll has
    to download again, which is what a real 30-minute interval does.
    """
    _pooled_client(hass, entry).clear_cache()


async def test_two_entries_on_one_credential_set_download_once(hass):
    """Issue #33: the national dataset must be downloaded once, not twice."""
    recorder = _Recorder()
    first = _entry(title="Home")
    second = _entry(latitude=51.5100, longitude=-0.1300, title="Away")

    with _patched_http(recorder):
        await _start_component(hass, first, second)

    assert recorder.tokens == 1, "one credential set must mean one token request"
    assert len(recorder.gets_to("/pfs/fuel-prices")) == 1, "prices downloaded twice"
    assert len(recorder.gets_to("/pfs")) == 1, "forecourts downloaded twice"

    # Both entries still got their own sensors and their own price.
    for entry in (first, second):
        entity_id = _station_sensor(hass, entry.entry_id)
        assert entity_id is not None, f"{entry.title} got no station sensor"
        assert hass.states.get(entity_id).state == "1.459"


async def test_entries_on_different_credentials_download_separately(hass):
    """Different credentials must not be pooled together."""
    recorder = _Recorder()
    first = _entry(client_id="account-one", title="One")
    second = _entry(client_id="account-two", title="Two")

    with _patched_http(recorder):
        await _start_component(hass, first, second)

    assert recorder.tokens == 2
    assert len(recorder.gets_to("/pfs/fuel-prices")) == 2
    assert len(recorder.gets_to("/pfs")) == 2


async def test_the_second_entry_reads_the_first_entrys_cache(hass):
    """The saving comes from the cache, so prove the cache was hit."""
    recorder = _Recorder()
    first = _entry(title="Home")
    second = _entry(latitude=51.5100, longitude=-0.1300, title="Away")

    with _patched_http(recorder):
        await _start_component(hass, first, second)

    first_coordinator = hass.data[DOMAIN][first.entry_id]
    second_coordinator = hass.data[DOMAIN][second.entry_id]
    assert first_coordinator.client is second_coordinator.client

    stats = first_coordinator.client.get_cache_stats()
    assert stats["hits"] > 0, "the second entry did not read the shared cache"
    assert stats["size"] > 0


async def test_unloading_one_entry_leaves_the_other_working(hass):
    """The shared client lives until the last entry on those credentials goes."""
    recorder = _Recorder()
    first = _entry(title="Home")
    second = _entry(latitude=51.5100, longitude=-0.1300, title="Away")
    key = client_key(first.data)

    with _patched_http(recorder):
        await _start_component(hass, first, second)
        assert key in hass.data[CLIENT_POOL_KEY]

        assert await hass.config_entries.async_unload(second.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert key in hass.data[CLIENT_POOL_KEY], "the first entry still needs it"
        assert first.entry_id in hass.data[DOMAIN]

        assert await hass.config_entries.async_unload(first.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert key not in hass.data[CLIENT_POOL_KEY]


async def test_reloading_one_entry_keeps_the_shared_client(hass):
    """A reload must not drop the client the other entry is still using."""
    recorder = _Recorder()
    first = _entry(title="Home")
    second = _entry(latitude=51.5100, longitude=-0.1300, title="Away")
    key = client_key(first.data)

    with _patched_http(recorder):
        await _start_component(hass, first, second)

        assert await hass.config_entries.async_reload(first.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

        assert key in hass.data[CLIENT_POOL_KEY]
        assert _station_sensor(hass, first.entry_id) is not None


async def test_prices_survive_a_failed_refresh(hass):
    """Issue #35 end to end: the entity keeps its price when a refresh fails."""
    recorder = _Recorder()
    entry = _entry()

    with _patched_http(recorder):
        await _start_component(hass, entry)

        entity_id = _station_sensor(hass, entry.entry_id)
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "1.459"

        # The API starts failing.
        recorder.fail = True
        _expire_cache(hass, entry)
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=31))
        await hass.async_block_till_done(wait_background_tasks=True)

        # The refresh really did go to the network and really did fail.
        assert len(recorder.gets_to("/pfs")) > 1, "the refresh never hit the API"
        assert hass.data[DOMAIN][entry.entry_id].consecutive_failures == 1

        state = hass.states.get(entity_id)

    assert state.state == "1.459", "the last known price must still be shown"
    assert state.attributes["data_stale"] is True
    assert state.attributes["data_last_updated"] is not None


async def test_entity_goes_unavailable_after_persistent_failure(hass):
    """The stale price is served for a while, then the entity gives up."""
    recorder = _Recorder()
    entry = _entry()

    with _patched_http(recorder):
        await _start_component(hass, entry)

        entity_id = _station_sensor(hass, entry.entry_id)
        assert entity_id is not None

        recorder.fail = True
        when = dt_util.utcnow()
        for _ in range(MAX_STALE_REFRESHES + 1):
            when = when + timedelta(minutes=31)
            _expire_cache(hass, entry)
            async_fire_time_changed(hass, when)
            await hass.async_block_till_done(wait_background_tasks=True)

        assert (
            hass.data[DOMAIN][entry.entry_id].consecutive_failures == MAX_STALE_REFRESHES + 1
        ), "the refresh timer did not fire on every interval"
        state = hass.states.get(entity_id)

    assert state.state == "unavailable"


async def test_every_selected_fuel_type_gets_a_cheapest_sensor(hass):
    """Guard against the sensor platform silently creating fewer entities."""
    recorder = _Recorder()
    entry = _entry()

    with _patched_http(recorder):
        await _start_component(hass, entry)

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    cheapest = [e for e in entities if "_cheapest_" in e.unique_id]
    assert len(cheapest) == len(FUEL_TYPES)
    assert len(entities) == len(FUEL_TYPES) + 1, "one station sensor plus the cheapest set"
