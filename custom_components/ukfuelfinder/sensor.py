"""Sensor platform for UK Fuel Finder."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTRIBUTION,
    CHEAPEST_DEVICE_ID,
    CONF_EXTRA_DECIMAL,
    CONF_FUEL_TYPES,
    CONF_LOCATION_SOURCE,
    CONF_STATION_SENSORS,
    DEFAULT_STATION_SENSORS,
    DOMAIN,
    FUEL_TYPES,
    LOCATION_SOURCE_STATIC,
)
from .coordinator import UKFuelFinderCoordinator


def _freshness_attributes(coordinator: UKFuelFinderCoordinator) -> dict[str, Any]:
    """Return the shared data-freshness attributes (issue #35).

    ``data_stale`` is True when the last refresh failed and the value on show
    comes from an earlier successful one. ``data_last_updated`` is when that
    successful refresh happened.
    """
    last_ok = getattr(coordinator, "last_successful_update", None)
    return {
        "data_stale": getattr(coordinator, "data_is_stale", False) is True,
        "data_last_updated": last_ok.isoformat() if isinstance(last_ok, datetime) else None,
    }


def _remove_station_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove this entry's station devices (issue #27).

    Used when per-station sensors are turned off, so the ones created earlier do
    not linger as unavailable entities. Home Assistant removes each device's
    entities along with it.
    """
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if any(
            domain == DOMAIN
            and identifier in (CHEAPEST_DEVICE_ID, f"{entry.entry_id}_{CHEAPEST_DEVICE_ID}")
            for domain, identifier in device.identifiers
        ):
            continue
        registry.async_remove_device(device.id)


def _is_stale_tolerance_exceeded(coordinator: UKFuelFinderCoordinator) -> bool:
    """Return True once too many refreshes in a row have failed."""
    return getattr(coordinator, "stale_tolerance_exceeded", False) is True


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up UK Fuel Finder sensors."""
    coordinator: UKFuelFinderCoordinator = hass.data[DOMAIN][entry.entry_id]

    known_sensors: set[tuple[str, str]] = set()
    station_sensors = entry.data.get(CONF_STATION_SENSORS, DEFAULT_STATION_SENSORS)
    if not station_sensors:
        _remove_station_devices(hass, entry)

    def _check_new_stations() -> None:
        """Check for new stations and create sensors."""
        if not coordinator.data or "stations" not in coordinator.data:
            return

        # Issue #41: when the coordinator removes a station that has been out of
        # range for two updates in a row, Home Assistant removes its device and
        # with it the sensors made for that station. Forget those keys, so the
        # sensors are made again if the station comes back into range. Reading
        # the list clears it, so each removal is acted on once and the sensors
        # are not made again on every later update (issue #44).
        removed = coordinator.take_removed_stations()
        if removed:
            forgotten = {key for key in known_sensors if key[0] in removed}
            known_sensors.difference_update(forgotten)

        # Get selected fuel types from config (default to all for backward compatibility)
        selected_fuel_types = entry.data.get(CONF_FUEL_TYPES, FUEL_TYPES)

        new_entities = []

        # Create regular station sensors (filtered by fuel type), unless turned off
        stations = coordinator.data["stations"] if station_sensors else {}
        for station_id, station_data in stations.items():
            for fuel_type in station_data["prices"].keys():
                # Skip unselected fuel types
                if fuel_type not in selected_fuel_types:
                    continue

                sensor_key = (station_id, fuel_type)
                if sensor_key not in known_sensors:
                    known_sensors.add(sensor_key)
                    new_entities.append(
                        UKFuelFinderSensor(
                            coordinator,
                            station_id,
                            fuel_type,
                            station_data,
                            entry,
                        )
                    )

        # Create cheapest sensors (one per selected fuel type)
        for fuel_type in selected_fuel_types:
            sensor_key = ("cheapest", fuel_type)
            if sensor_key not in known_sensors:
                known_sensors.add(sensor_key)
                new_entities.append(UKFuelFinderCheapestSensor(coordinator, fuel_type, entry))

        if new_entities:
            async_add_entities(new_entities)

    _check_new_stations()
    entry.async_on_unload(coordinator.async_add_listener(_check_new_stations))


class UKFuelFinderSensor(CoordinatorEntity[UKFuelFinderCoordinator], SensorEntity):
    """Representation of a UK Fuel Finder sensor."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "GBP"
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:gas-station"

    def __init__(
        self,
        coordinator: UKFuelFinderCoordinator,
        station_id: str,
        fuel_type: str,
        station_data: dict,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)

        self._station_id = station_id
        self._fuel_type = fuel_type
        if entry.data.get(CONF_EXTRA_DECIMAL, False):
            self._attr_suggested_display_precision = 3

        # New entries (v1.6.0+) have CONF_LOCATION_SOURCE — prefix to avoid clashes
        # Legacy entries keep original IDs for backward compat
        if CONF_LOCATION_SOURCE in entry.data:
            self._attr_unique_id = f"{entry.entry_id}_{station_id}_{fuel_type}"
            device_id = f"{entry.entry_id}_{station_id}"
        else:
            self._attr_unique_id = f"{station_id}_{fuel_type}"
            device_id = station_id

        # Set entity name to fuel type
        self._attr_name = fuel_type.replace("_", " ").title()

        # Device info for grouping
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=station_data["info"]["trading_name"],
            manufacturer=station_data["info"]["brand"],
            model="Fuel Station",
        )

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor in pounds."""
        if not self.coordinator.data or "stations" not in self.coordinator.data:
            return None

        station = self.coordinator.data["stations"].get(self._station_id)
        if not station:
            return None

        price_pence = station["prices"].get(self._fuel_type)
        if price_pence is None:
            return None

        # Convert pence to pounds
        return round(price_pence / 100, 3)

    @property
    def extra_state_attributes(self) -> dict[str, any]:
        """Return additional attributes."""
        if not self.coordinator.data or "stations" not in self.coordinator.data:
            return {}

        station = self.coordinator.data["stations"].get(self._station_id)
        if not station:
            return {}

        info = station["info"]
        price_pence = station["prices"].get(self._fuel_type)
        price_timestamp = station.get("price_timestamps", {}).get(self._fuel_type)

        return {
            "station_name": info["trading_name"],
            "brand": info["brand"],
            "address": info["address"],
            "distance_km": round(station["distance"], 2),
            "latitude": info["latitude"],
            "longitude": info["longitude"],
            "phone": info.get("phone"),
            "fuel_type": self._fuel_type,
            "price_pence": price_pence,
            "price_last_updated": price_timestamp.isoformat() if price_timestamp else None,
            # Metadata fields
            "is_supermarket": info.get("is_supermarket"),
            "is_motorway": info.get("is_motorway"),
            "amenities": info.get("amenities", []),
            "opening_times": info.get("opening_times", {}),
            "fuel_types_available": info.get("fuel_types_available", []),
            "organization_name": info.get("organization_name"),
            "temporary_closure": info.get("temporary_closure"),
            "permanent_closure": info.get("permanent_closure"),
            "attribution": ATTRIBUTION,
            **_freshness_attributes(self.coordinator),
        }

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Issue #35: a failed refresh must not blank out a price we already have,
        so this depends on there being data rather than on the last refresh
        succeeding. Once too many refreshes in a row have failed the coordinator
        stops serving the stale data and the sensor goes unavailable again.
        """
        if self.coordinator.data is None:
            return False

        if _is_stale_tolerance_exceeded(self.coordinator):
            return False

        if "stations" not in self.coordinator.data:
            return False

        station = self.coordinator.data["stations"].get(self._station_id)
        return station is not None and self._fuel_type in station.get("prices", {})


class UKFuelFinderCheapestSensor(CoordinatorEntity[UKFuelFinderCoordinator], SensorEntity):
    """Sensor showing the cheapest price for a fuel type."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "GBP"
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:gas-station"

    def __init__(
        self, coordinator: UKFuelFinderCoordinator, fuel_type: str, entry: ConfigEntry
    ) -> None:
        """Initialize the cheapest sensor."""
        super().__init__(coordinator)
        self._fuel_type = fuel_type
        if entry.data.get(CONF_EXTRA_DECIMAL, False):
            self._attr_suggested_display_precision = 3

        # New entries (v1.6.0+) have CONF_LOCATION_SOURCE — prefix to avoid clashes
        if CONF_LOCATION_SOURCE in entry.data:
            self._attr_unique_id = f"{entry.entry_id}_{CHEAPEST_DEVICE_ID}_{fuel_type}"
            device_id = f"{entry.entry_id}_{CHEAPEST_DEVICE_ID}"
        else:
            self._attr_unique_id = f"{CHEAPEST_DEVICE_ID}_{fuel_type}"
            device_id = CHEAPEST_DEVICE_ID

        self._attr_name = f"Cheapest {fuel_type.replace('_', ' ').title()}"

        # Device name: use tracked entity's friendly name for dynamic entries
        location_source = entry.data.get(CONF_LOCATION_SOURCE, LOCATION_SOURCE_STATIC)
        if location_source != LOCATION_SOURCE_STATIC:
            entity_state = coordinator.hass.states.get(location_source)
            person_name = (
                entity_state.attributes.get("friendly_name", location_source)
                if entity_state
                else location_source
            )
            device_name = person_name
        else:
            device_name = "Cheapest Fuel Prices"

        # Device info for grouping
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=device_name,
            manufacturer="UK Fuel Finder",
            model="Aggregate Sensor",
        )

    @property
    def native_value(self) -> float | None:
        """Return the cheapest price in pounds."""
        cheapest = self.coordinator.get_cheapest_fuel(self._fuel_type)
        if not cheapest:
            return None
        return round(cheapest["price"] / 100, 3)

    @property
    def extra_state_attributes(self) -> dict[str, any]:
        """Return station attributes for the cheapest price."""
        cheapest = self.coordinator.get_cheapest_fuel(self._fuel_type)
        if not cheapest:
            return {}

        attrs = {
            "station_name": cheapest["trading_name"],
            "brand": cheapest["brand"],
            "address": cheapest["address"],
            "distance_km": round(cheapest["distance"], 2),
            "latitude": cheapest["latitude"],
            "longitude": cheapest["longitude"],
            "phone": cheapest.get("phone"),
            "fuel_type": self._fuel_type,
            "price_pence": cheapest["price"],
            "price_last_updated": cheapest.get("price_last_updated"),
            "station_id": cheapest["station_id"],
            # Metadata fields
            "is_supermarket": cheapest.get("is_supermarket"),
            "is_motorway": cheapest.get("is_motorway"),
            "amenities": cheapest.get("amenities", []),
            "opening_times": cheapest.get("opening_times", {}),
            "fuel_types_available": cheapest.get("fuel_types_available", []),
            "organization_name": cheapest.get("organization_name"),
            "temporary_closure": cheapest.get("temporary_closure"),
            "permanent_closure": cheapest.get("permanent_closure"),
            "attribution": ATTRIBUTION,
        }

        # Add location source diagnostic attributes when in dynamic mode
        if (
            hasattr(self.coordinator, "location_manager")
            and self.coordinator.location_manager
            and self.coordinator.location_manager.is_dynamic
        ):
            attrs["location_source"] = self.coordinator.location_manager.source_entity_id
            attrs["search_latitude"] = self.coordinator.location_manager.latitude
            attrs["search_longitude"] = self.coordinator.location_manager.longitude

        attrs.update(_freshness_attributes(self.coordinator))

        return attrs

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Issue #35: keep showing the last known cheapest price after a failed
        refresh, until too many refreshes in a row have failed.
        """
        if self.coordinator.data is None:
            return False

        if _is_stale_tolerance_exceeded(self.coordinator):
            return False

        # Sensor is available if we can find at least one station with this fuel type
        cheapest = self.coordinator.get_cheapest_fuel(self._fuel_type)
        return cheapest is not None
