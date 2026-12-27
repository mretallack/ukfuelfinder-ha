"""Data update coordinator for UK Fuel Finder."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client_pool import async_acquire_client, async_release_client
from .const import (
    CHEAPEST_DEVICE_ID,
    CONF_CHEAPEST_RADIUS,
    CONF_LOCATION_SOURCE,
    CONF_RADIUS,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
    LOCATION_SOURCE_STATIC,
    MAX_STALE_REFRESHES,
)
from .location import LocationManager

_LOGGER = logging.getLogger(__name__)


def _entry_scoped_identifier(entry_id: str, station_id: str) -> str:
    """Return the device identifier for a station scoped to a config entry."""
    return f"{entry_id}_{station_id}"


def _strip_entry_prefix(entry_id: str, identifier: str) -> str:
    """Return an identifier with any "<entry_id>_" prefix removed.

    Devices are registered either with the bare id (legacy) or scoped to the
    config entry to avoid clashes between entries.
    """
    prefix = f"{entry_id}_"
    return identifier[len(prefix) :] if identifier.startswith(prefix) else identifier


class UKFuelFinderCoordinator(DataUpdateCoordinator):
    """Class to manage fetching UK Fuel Finder data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_data: dict[str, Any],
        client: Any | None = None,
        fetch_lock: asyncio.Lock | None = None,
    ) -> None:
        """Initialize coordinator.

        The API client is shared between every entry that uses the same
        credentials (issues #33 and #34). It is acquired here unless a caller
        passes one in.
        """
        self.entry_data = entry_data
        self.config_entry = None  # Set by __init__.py after coordinator creation
        self.previous_stations: set[str] = set()
        self.missing_stations: dict[str, int] = {}  # station_id -> missing_count
        # Station ids whose device this coordinator removed as stale. The sensor
        # platform reads this to forget the sensors it made for them, so they are
        # made again if the station comes back (issue #41). It is read once per
        # removal, through take_removed_stations(), so a station that has come
        # back is not made again on every later update (issue #44).
        self.removed_stations: set[str] = set()
        self.location_manager: LocationManager | None = None

        # Issue #35: freshness bookkeeping for the last known good prices.
        self.last_successful_update: datetime | None = None
        self.consecutive_failures = 0

        if client is None:
            client, fetch_lock = async_acquire_client(hass, entry_data)
            self._owns_client = True
        else:
            self._owns_client = False

        self.client = client
        self._fetch_lock = fetch_lock or asyncio.Lock()

        update_interval = timedelta(minutes=entry_data[CONF_UPDATE_INTERVAL])

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=update_interval,
        )

    def release_client(self) -> None:
        """Release this entry's reference to the shared API client."""
        if self._owns_client:
            async_release_client(self.hass, self.entry_data)
            self._owns_client = False

    def take_removed_stations(self) -> set[str]:
        """Return the stations removed since the last call, and forget them.

        The sensor platform calls this to find the stations whose sensors it has
        to make again. Reading the set clears it, so each removal is acted on
        once instead of on every update (issue #44).
        """
        removed = self.removed_stations
        self.removed_stations = set()
        return removed

    @property
    def data_is_stale(self) -> bool:
        """Return True when the last refresh failed and older data is still served."""
        return self.consecutive_failures > 0 and self.data is not None

    @property
    def stale_tolerance_exceeded(self) -> bool:
        """Return True once too many refreshes in a row have failed (issue #35)."""
        return self.consecutive_failures > MAX_STALE_REFRESHES

    @callback
    def _async_refresh_finished(self) -> None:
        """Let the entities see every failed refresh, not just the first.

        Home Assistant only notifies the listeners when the success flag flips or
        the data changes, so once a refresh has failed the second and later
        failures in the run are invisible. Sensor availability depends on how many
        refreshes have failed in a row (issue #35), so each failure has to reach
        the entities or a sensor could sit on a stale price for ever instead of
        going unavailable.
        """
        if not self.last_update_success:
            self.async_update_listeners()

    def setup_location_manager(
        self,
        location_source: str,
        fallback_lat: float,
        fallback_lon: float,
    ) -> None:
        """Set up the location manager for this coordinator.

        Args:
            location_source: Entity ID to track, or "static" for fixed coordinates.
            fallback_lat: Fallback latitude (HA home or user-configured).
            fallback_lon: Fallback longitude (HA home or user-configured).
        """
        self.location_manager = LocationManager(
            hass=self.hass,
            location_source=location_source,
            fallback_latitude=fallback_lat,
            fallback_longitude=fallback_lon,
            on_location_changed=self._on_location_changed,
        )

    async def _on_location_changed(self) -> None:
        """Handle dynamic location change — re-filter stations."""
        await self.async_request_refresh()

    def get_cheapest_fuel(self, fuel_type: str) -> dict[str, Any] | None:
        """Find the cheapest price for a given fuel type.

        Args:
            fuel_type: Fuel type to search for (e.g., "e10", "b7")

        Returns:
            Dictionary with station info and price, or None if no stations have this fuel type
        """
        if not self.data or "stations" not in self.data:
            return None

        cheapest = None
        cheapest_price = float("inf")
        cheapest_radius = self.entry_data.get(CONF_CHEAPEST_RADIUS, self.entry_data[CONF_RADIUS])

        for station_id, station_data in self.data["stations"].items():
            distance = station_data.get("distance", 0)
            if distance > cheapest_radius:
                continue

            price = station_data["prices"].get(fuel_type)
            if price and price < cheapest_price:
                cheapest_price = price
                price_timestamp = station_data.get("price_timestamps", {}).get(fuel_type)
                cheapest = {
                    "station_id": station_id,
                    "price": price,
                    "price_last_updated": price_timestamp.isoformat() if price_timestamp else None,
                    **station_data["info"],
                    "distance": station_data["distance"],
                }

        # Fallback: if no station matched cheapest_radius, search all stations within search radius
        if cheapest is None:
            for station_id, station_data in self.data["stations"].items():
                price = station_data["prices"].get(fuel_type)
                if price and price < cheapest_price:
                    cheapest_price = price
                    price_timestamp = station_data.get("price_timestamps", {}).get(fuel_type)
                    cheapest = {
                        "station_id": station_id,
                        "price": price,
                        "price_last_updated": (
                            price_timestamp.isoformat() if price_timestamp else None
                        ),
                        **station_data["info"],
                        "distance": station_data["distance"],
                    }

        return cheapest

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from API."""
        try:
            # Get current coordinates (from location manager or static fallback)
            if self.location_manager:
                latitude = self.location_manager.latitude
                longitude = self.location_manager.longitude
            else:
                latitude = self.entry_data[CONF_LATITUDE]
                longitude = self.entry_data[CONF_LONGITUDE]

            # Fetch nearby stations and prices. The lock is shared by every entry
            # using the same credentials, so when two entries refresh together the
            # second one is served from the shared client's cache instead of
            # downloading the national dataset again (issues #33 and #34).
            async with self._fetch_lock:
                nearby_stations = await self.hass.async_add_executor_job(
                    self.client.search_by_location,
                    latitude,
                    longitude,
                    self.entry_data[CONF_RADIUS],
                )

                # Fetch all prices
                all_pfs = await self.hass.async_add_executor_job(self.client.get_all_pfs_prices)

            # Build station data
            stations = {}

            for distance, station_info in nearby_stations:
                station_id = station_info.node_id

                # Get prices for this station from PFS objects
                station_prices = {}
                station_price_timestamps = {}
                for pfs in all_pfs:
                    if pfs.node_id == station_id:
                        for fuel_price in pfs.fuel_prices:
                            if fuel_price.price is not None:
                                fuel_type = fuel_price.fuel_type.lower().replace(" ", "_")
                                station_prices[fuel_type] = fuel_price.price
                                station_price_timestamps[fuel_type] = fuel_price.price_last_updated

                # Build address string from location
                address_parts = []
                if station_info.location:
                    if station_info.location.address_line_1:
                        address_parts.append(station_info.location.address_line_1)
                    if station_info.location.city:
                        address_parts.append(station_info.location.city)
                    if station_info.location.postcode:
                        address_parts.append(station_info.location.postcode)
                address = ", ".join(address_parts) if address_parts else None

                stations[station_id] = {
                    "info": {
                        "id": station_id,
                        "trading_name": station_info.trading_name,
                        "address": address,
                        "brand": station_info.brand_name,
                        "latitude": (
                            station_info.location.latitude if station_info.location else None
                        ),
                        "longitude": (
                            station_info.location.longitude if station_info.location else None
                        ),
                        "phone": station_info.public_phone_number,
                        # Metadata fields
                        "is_supermarket": station_info.is_supermarket_service_station,
                        "is_motorway": station_info.is_motorway_service_station,
                        "amenities": station_info.amenities or [],
                        "opening_times": station_info.opening_times or {},
                        "fuel_types_available": station_info.fuel_types or [],
                        "organization_name": station_info.mft_organisation_name,
                        "temporary_closure": station_info.temporary_closure,
                        "permanent_closure": station_info.permanent_closure,
                    },
                    "distance": distance,
                    "prices": station_prices,
                    "price_timestamps": station_price_timestamps,
                }

            # Handle stale station removal with grace period
            current_stations = set(stations.keys())

            # Build known stations from device registry if previous_stations is empty (e.g. after restart)
            if not self.previous_stations and self.config_entry:
                device_registry = dr.async_get(self.hass)
                for dev in dr.async_entries_for_config_entry(
                    device_registry, self.config_entry.entry_id
                ):
                    for domain, identifier in dev.identifiers:
                        if domain != DOMAIN:
                            continue
                        # Normalise to the raw station id, dropping any entry prefix
                        station_id = _strip_entry_prefix(self.config_entry.entry_id, identifier)
                        # Skip the cheapest aggregate device, which is registered
                        # either as "cheapest" (legacy) or "<entry_id>_cheapest"
                        if station_id == CHEAPEST_DEVICE_ID:
                            continue
                        self.previous_stations.add(station_id)

            _LOGGER.debug(
                "Stale check: previous_stations=%s, current_stations=%s, missing_stations=%s",
                self.previous_stations,
                current_stations,
                self.missing_stations,
            )

            # Increment counter for stations still missing
            for station_id in list(self.missing_stations.keys()):
                if station_id not in current_stations:
                    self.missing_stations[station_id] += 1

            # Track newly disappeared stations
            newly_disappeared = (
                self.previous_stations - current_stations - set(self.missing_stations.keys())
            )
            for station_id in newly_disappeared:
                self.missing_stations[station_id] = 1
                _LOGGER.debug(
                    "Station %s newly disappeared, entering grace period (count=1)", station_id
                )

            # Reset count for stations that reappeared
            reappeared = current_stations & set(self.missing_stations.keys())
            for station_id in reappeared:
                _LOGGER.debug("Station %s reappeared, resetting missing counter", station_id)
                del self.missing_stations[station_id]

            # Remove devices after 2 update cycles (grace period)
            if self.config_entry:
                device_registry = dr.async_get(self.hass)
                for station_id, missing_count in list(self.missing_stations.items()):
                    _LOGGER.debug("Station %s missing count: %d", station_id, missing_count)
                    if missing_count >= 2:
                        device = device_registry.async_get_device(
                            identifiers={(DOMAIN, station_id)}
                        )
                        if not device and self.config_entry:
                            device = device_registry.async_get_device(
                                identifiers={
                                    (
                                        DOMAIN,
                                        _entry_scoped_identifier(
                                            self.config_entry.entry_id, station_id
                                        ),
                                    )
                                }
                            )
                        if device:
                            device_registry.async_remove_device(device.id)
                            self.removed_stations.add(station_id)
                            _LOGGER.info(
                                "Removed stale station %s after %d update cycles",
                                station_id,
                                missing_count,
                            )
                        else:
                            _LOGGER.debug(
                                "Device for stale station %s not found in registry", station_id
                            )
                        del self.missing_stations[station_id]

            self.previous_stations = current_stations

            self.last_successful_update = dt_util.utcnow()
            self.consecutive_failures = 0

            return {"stations": stations}

        except asyncio.CancelledError:
            raise
        except TimeoutError:
            self.consecutive_failures += 1
            raise
        except Exception as err:
            self.consecutive_failures += 1
            if "authentication" in str(err).lower() or "unauthorized" in str(err).lower():
                raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
            raise UpdateFailed(f"Error fetching data: {err}") from err
