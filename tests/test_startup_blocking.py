"""Regression tests for issue #31.

Issue #31: the first data refresh blocked Home Assistant startup.

``async_setup_entry`` used to await ``coordinator.async_config_entry_first_refresh()``.
``get_all_pfs_prices`` downloads every UK station price and takes minutes, so the
config entry setup - and with it HA startup - waited for it.

The fix starts the first refresh as a background task and lets the sensor platform
pick the data up from the coordinator listener. These tests replace the network
fetch with a stand-in coroutine and time the config entry setup.

Run:

    PYTHONPATH=. venv/bin/python -m pytest tests/test_startup_blocking.py -v
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ukfuelfinder.const import DOMAIN, FUEL_TYPES
from custom_components.ukfuelfinder.coordinator import UKFuelFinderCoordinator

# How long the stand-in for the real (minutes long) fetch takes.
SLOW_FETCH_SECONDS = 3.0

# Setup must return well inside this, even when the fetch is slow.
NON_BLOCKING_DEADLINE = 1.0


def _make_entry() -> MockConfigEntry:
    """Build a config entry matching the integration's own schema."""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            "client_id": "test_id",
            "client_secret": "test_secret",
            "environment": "test",
            "latitude": 51.5074,
            "longitude": -0.1278,
            "radius": 5.0,
            "update_interval": 30,
        },
    )


async def _slow_update(self) -> dict:
    """Stand-in for ``get_all_pfs_prices``: slow, then returns no stations."""
    await asyncio.sleep(SLOW_FETCH_SECONDS)
    return {"stations": {}}


async def _fast_update(self) -> dict:
    """Immediate fetch, for the sanity check."""
    return {"stations": {}}


async def _failing_update(self) -> dict:
    """Stand-in for the fetch when the network is down."""
    raise UpdateFailed("Network error")


async def test_setup_entry_returns_before_first_refresh_finishes(hass):
    """Issue #31: setup must not wait for the first fetch."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _slow_update),
    ):
        started = time.monotonic()
        setup_task = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
        blocked_for: float | None = None
        try:
            await asyncio.wait_for(asyncio.shield(setup_task), timeout=NON_BLOCKING_DEADLINE)
        except TimeoutError:
            blocked_for = time.monotonic() - started
        finally:
            # Let the in-flight setup and the background refresh finish cleanly.
            if not setup_task.done():
                await setup_task
            await hass.async_block_till_done(wait_background_tasks=True)

    assert blocked_for is None, (
        f"async_setup_entry blocked for {blocked_for:.2f}s waiting on the first "
        f"refresh (issue #31); it must return within {NON_BLOCKING_DEADLINE:.1f}s."
    )


async def test_background_first_refresh_still_loads_data(hass):
    """The slow fetch still lands, and the sensors are created, after setup."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _slow_update),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.data == {"stations": {}}
    assert coordinator.last_update_success

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    # No stations in this fixture, so only the cheapest sensors are created.
    assert len(entities) == len(FUEL_TYPES)


async def test_setup_completes_and_data_available_with_fast_fetch(hass):
    """Sanity check: the harness measures blocking, not a broken setup."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _fast_update),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.data == {"stations": {}}


async def test_setup_survives_a_failing_first_fetch(hass):
    """A first fetch that fails must not stop the entry from loading."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _failing_update),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED

    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.last_update_success is False
    assert coordinator.data is None

    # sensor.py only creates entities once there is data.
    registry = er.async_get(hass)
    assert er.async_entries_for_config_entry(registry, entry.entry_id) == []


async def test_failed_first_fetch_is_retried_on_the_next_interval(hass):
    """After a failed first fetch the integration tries again on its interval."""
    calls = 0

    async def _fail_then_succeed(self) -> dict:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise UpdateFailed("Network error")
        return {"stations": {}}

    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _fail_then_succeed),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert calls == 1

        # Advance past the 30 minute update interval.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=31))
        await hass.async_block_till_done(wait_background_tasks=True)

        coordinator = hass.data[DOMAIN][entry.entry_id]

    assert calls == 2
    assert coordinator.last_update_success is True
    assert coordinator.data == {"stations": {}}

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) == len(FUEL_TYPES)


async def test_unload_while_the_first_fetch_is_running(hass):
    """Unloading mid-refresh must be clean; the background fetch is cancelled."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    with (
        patch("ukfuelfinder.FuelFinderClient"),
        patch.object(UKFuelFinderCoordinator, "_async_update_data", _slow_update),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        # The 3 second fetch is still running at this point.
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert entry.entry_id not in hass.data.get(DOMAIN, {})
