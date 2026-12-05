"""Shared FuelFinderClient pool for UK Fuel Finder.

Issues #33 and #34: every config entry used to build its own ``FuelFinderClient``.
Two entries on the same credentials therefore held two OAuth tokens, two HTTP
sessions, two rate limiters and two independent caches, and each downloaded the
whole national dataset on its own schedule. Sharing one client per credential
set gives one token, one session and one cache, so the second entry's refresh is
served from the library's own cache instead of the network.

The pool is keyed on the client ID plus the environment, so entries that point at
different accounts, or at the test API rather than production, never share.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET
from homeassistant.core import HomeAssistant

from .const import CONF_ENVIRONMENT, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Kept at the top level of hass.data, not under hass.data[DOMAIN], so that the
# per-entry map stays a plain {entry_id: coordinator} mapping.
CLIENT_POOL_KEY = f"{DOMAIN}_clients"

ClientKey = tuple[str, str]


def client_key(entry_data: dict[str, Any]) -> ClientKey:
    """Return the pool key for a config entry: client ID plus environment."""
    return (entry_data[CONF_CLIENT_ID], entry_data[CONF_ENVIRONMENT])


def _pool(hass: HomeAssistant) -> dict[ClientKey, dict[str, Any]]:
    """Return the shared client pool, creating it on first use."""
    pool: dict[ClientKey, dict[str, Any]] = hass.data.setdefault(CLIENT_POOL_KEY, {})
    return pool


def async_acquire_client(
    hass: HomeAssistant, entry_data: dict[str, Any]
) -> tuple[Any, asyncio.Lock]:
    """Return the shared ``(client, fetch lock)`` for this credential set.

    The client is created on the first call for a key and reused by every later
    entry with the same credentials. The lock serialises fetches for that
    credential set, so when two entries refresh together the second one reads the
    first one's cached response instead of downloading the national dataset again.
    """
    pool = _pool(hass)
    key = client_key(entry_data)
    shared = pool.get(key)

    if shared is None:
        from ukfuelfinder import FuelFinderClient

        shared = {
            "client": FuelFinderClient(
                client_id=entry_data[CONF_CLIENT_ID],
                client_secret=entry_data[CONF_CLIENT_SECRET],
                environment=entry_data[CONF_ENVIRONMENT],
            ),
            "lock": asyncio.Lock(),
            "refs": 0,
        }
        pool[key] = shared
        _LOGGER.debug("Created shared FuelFinderClient for client id %s", key[0])

    shared["refs"] += 1
    return shared["client"], shared["lock"]


def async_release_client(hass: HomeAssistant, entry_data: dict[str, Any]) -> None:
    """Drop one reference, removing the shared client when the last entry goes."""
    pool = _pool(hass)
    key = client_key(entry_data)
    shared = pool.get(key)
    if shared is None:
        return

    shared["refs"] -= 1
    if shared["refs"] <= 0:
        pool.pop(key, None)
        _LOGGER.debug("Released shared FuelFinderClient for client id %s", key[0])
