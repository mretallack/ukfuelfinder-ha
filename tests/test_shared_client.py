"""Tests for the shared API client pool (issues #33 and #34).

Issue #33: two entries on the same credentials downloaded the whole national
dataset twice per interval. Issue #34: the same two entries held two OAuth
tokens for one credential set, and one of them kept getting HTTP 403.

Both come from the same place: every config entry built its own
``FuelFinderClient``. These tests cover the pool that shares one client per
credential set, and the lock that stops two entries downloading at once.

Run:

    PYTHONPATH=. venv/bin/python -m pytest tests/test_shared_client.py -v
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import MagicMock, patch

import pytest

from custom_components.ukfuelfinder.client_pool import (
    CLIENT_POOL_KEY,
    client_key,
)
from custom_components.ukfuelfinder.coordinator import UKFuelFinderCoordinator

ENTRY_DATA = {
    "client_id": "test_id",
    "client_secret": "test_secret",
    "environment": "test",
    "latitude": 51.5074,
    "longitude": -0.1278,
    "radius": 5.0,
    "update_interval": 30,
}


def _entry_data(**overrides) -> dict:
    """Return a copy of the entry data with the given keys replaced."""
    return {**ENTRY_DATA, **overrides}


def _fresh_client(**kwargs) -> MagicMock:
    """Stand-in client factory: one fresh mock per construction call."""
    return MagicMock()


async def test_entries_with_same_credentials_share_one_client(hass):
    """Two entries on one credential set must use the same client object."""
    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client) as mock_client:
        first = UKFuelFinderCoordinator(hass, _entry_data())
        second = UKFuelFinderCoordinator(hass, _entry_data())

        assert first.client is second.client
        assert mock_client.call_count == 1


async def test_entries_with_different_client_ids_get_own_clients(hass):
    """Different accounts must never share a client."""
    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client) as mock_client:
        first = UKFuelFinderCoordinator(hass, _entry_data(client_id="one"))
        second = UKFuelFinderCoordinator(hass, _entry_data(client_id="two"))

        assert first.client is not second.client
        assert mock_client.call_count == 2
        assert mock_client.call_args_list[0].kwargs["client_id"] == "one"
        assert mock_client.call_args_list[1].kwargs["client_id"] == "two"


async def test_environment_is_part_of_the_key(hass):
    """The test API and production must never share a client."""
    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client) as mock_client:
        first = UKFuelFinderCoordinator(hass, _entry_data(environment="production"))
        second = UKFuelFinderCoordinator(hass, _entry_data(environment="test"))

        assert first.client is not second.client
        assert mock_client.call_count == 2
        assert mock_client.call_args_list[0].kwargs["environment"] == "production"
        assert mock_client.call_args_list[1].kwargs["environment"] == "test"


async def test_client_is_kept_until_the_last_entry_unloads(hass):
    """The shared client lives exactly as long as an entry still needs it."""
    entry_data = _entry_data()
    key = client_key(entry_data)

    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client):
        first = UKFuelFinderCoordinator(hass, entry_data)
        second = UKFuelFinderCoordinator(hass, entry_data)
        assert key in hass.data[CLIENT_POOL_KEY]

        first.release_client()
        assert key in hass.data[CLIENT_POOL_KEY], "second entry still needs the client"

        second.release_client()
        assert key not in hass.data[CLIENT_POOL_KEY]


async def test_release_is_idempotent(hass):
    """Releasing twice must not drive the reference count negative."""
    entry_data = _entry_data()
    key = client_key(entry_data)

    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client):
        coordinator = UKFuelFinderCoordinator(hass, entry_data)
        coordinator.release_client()
        coordinator.release_client()

        assert key not in hass.data[CLIENT_POOL_KEY]


async def test_fetches_for_one_credential_set_are_serialised(hass):
    """Two entries must not download the national dataset at the same time.

    With the fetch lock held, the second entry waits for the first and is then
    served from the shared client's cache instead of the network.
    """
    entry_data = _entry_data()
    in_flight = 0
    max_in_flight = 0
    calls = 0

    def slow_price_fetch():
        nonlocal in_flight, max_in_flight, calls
        calls += 1
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        time.sleep(0.05)
        in_flight -= 1
        return []

    def make_client(**kwargs):
        client = MagicMock()
        client.search_by_location = lambda *args, **kwargs: []
        client.get_all_pfs_prices = slow_price_fetch
        return client

    with patch("ukfuelfinder.FuelFinderClient", side_effect=make_client):
        first = UKFuelFinderCoordinator(hass, entry_data)
        second = UKFuelFinderCoordinator(hass, entry_data)

        assert first.client is second.client

        await asyncio.gather(
            first._async_update_data(),
            second._async_update_data(),
        )

    assert calls == 2
    assert max_in_flight == 1, "the two entries downloaded at the same time"


async def test_failed_refresh_does_not_block_the_other_entry(hass):
    """A failing fetch must still release the lock for the other entry."""
    entry_data = _entry_data()

    def make_client(**kwargs):
        client = MagicMock()
        client.search_by_location = MagicMock(side_effect=RuntimeError("Network down"))
        client.get_all_pfs_prices = lambda: []
        return client

    with patch("ukfuelfinder.FuelFinderClient", side_effect=make_client):
        first = UKFuelFinderCoordinator(hass, entry_data)
        second = UKFuelFinderCoordinator(hass, entry_data)

        results = await asyncio.gather(
            first._async_update_data(),
            second._async_update_data(),
            return_exceptions=True,
        )

    assert all(isinstance(result, Exception) for result in results)
    assert not first._fetch_lock.locked()
    assert not second._fetch_lock.locked()


@pytest.mark.parametrize(
    ("first_id", "second_id", "should_share"),
    [
        ("same", "same", True),
        ("same", "other", False),
    ],
)
async def test_shared_client_matches_credential_identity(hass, first_id, second_id, should_share):
    """A plain table of which entries share and which do not."""
    with patch("ukfuelfinder.FuelFinderClient", side_effect=_fresh_client):
        first = UKFuelFinderCoordinator(hass, _entry_data(client_id=first_id))
        second = UKFuelFinderCoordinator(hass, _entry_data(client_id=second_id))

        assert (first.client is second.client) is should_share
