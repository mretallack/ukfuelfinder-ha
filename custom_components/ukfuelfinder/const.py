"""Constants for UK Fuel Finder integration."""

DOMAIN = "ukfuelfinder"

# Configuration keys
CONF_ENVIRONMENT = "environment"
CONF_RADIUS = "radius"
CONF_CHEAPEST_RADIUS = "cheapest_radius"
CONF_UPDATE_INTERVAL = "update_interval"
CONF_FUEL_TYPES = "fuel_types"
CONF_LOCATION_SOURCE = "location_source"
# Issue #27: when False only the cheapest sensors are created, no per-station ones.
CONF_STATION_SENSORS = "station_sensors"
DEFAULT_STATION_SENSORS = True

# Location source options
LOCATION_SOURCE_STATIC = "static"

# Device identifier for the aggregate "cheapest prices" device. The legacy
# (pre-v1.6.0) form is the bare id; newer entries scope it to the config entry
# as "<entry_id>_cheapest" to avoid clashes between entries.
CHEAPEST_DEVICE_ID = "cheapest"

# Defaults
DEFAULT_ENVIRONMENT = "production"
DEFAULT_RADIUS = 5.0
DEFAULT_UPDATE_INTERVAL = 30

# Limits
MIN_RADIUS = 0.1
MAX_RADIUS = 50.0
MIN_UPDATE_INTERVAL = 5
MAX_UPDATE_INTERVAL = 1440

# Issue #35: after this many failed refreshes in a row the last known prices are
# no longer served and the sensors become unavailable again.
MAX_STALE_REFRESHES = 3

# Fuel types
# Maps to API fuel type codes (normalized to lowercase with underscores)
# API returns: E10, E5, B7, B7_STANDARD, B7_PREMIUM, LPG, etc.
# We normalize to: e10, e5, b7, b7_standard, b7_premium, lpg
FUEL_TYPES = [
    "e10",  # Unleaded petrol (10% ethanol)
    "e5",  # Premium unleaded (5% ethanol)
    "b7",  # Diesel (7% biodiesel)
    "b7_standard",  # Standard diesel
    "b7_premium",  # Premium diesel
    "lpg",  # Liquefied petroleum gas
]

# Attribution
ATTRIBUTION = "Data provided by UK Government Fuel Finder"

# Additional configuration options
CONF_EXTRA_DECIMAL = "extra_decimal"
DEFAULT_EXTRA_DECIMAL = False
