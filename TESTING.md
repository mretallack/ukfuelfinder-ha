# Testing Guide

## Overview

The UK Fuel Finder integration is covered by three kinds of test:

- **Unit tests** against a mocked API client. This is most of the suite.
- **End-to-end tests** (`test_shared_download_e2e.py`) that run the real `ukfuelfinder` library with only its HTTP layer stubbed, so they can count the requests that actually leave the process.
- **A standalone script** (`test_api_integration.py`) that talks to the real API and needs credentials.

CI runs the first two. The script is run by hand.

## Test Structure

```
tests/
├── conftest.py                        # Enables custom integrations, loads the HA test plugin
├── test_cheapest_sensor.py            # Cheapest sensor entity (10 tests)
├── test_config_flow.py                # Config flow, reauth, reconfigure, option storage (19 tests)
├── test_coordinator.py                # Data updates, auth failures, network errors (7 tests)
├── test_coordinator_metadata.py       # Cheapest calculation and station metadata (6 tests)
├── test_dynamic_location.py           # Following a person through a move, end to end (4 tests)
├── test_extra_decimal.py              # The 3-decimal display option (3 tests)
├── test_init.py                       # Entry setup and unload (2 tests)
├── test_location.py                   # LocationManager: static, dynamic, fallbacks, debounce (16 tests)
├── test_multiple_locations.py         # Two entries on one client ID (1 test)
├── test_sensor.py                     # Sensor platform: creation, filtering, attributes (10 tests)
├── test_shared_client.py              # One API client per credential set (9 tests)
├── test_shared_download_e2e.py        # The national dataset downloaded once (8 tests)
├── test_stale_data.py                 # Last known prices kept through a failed refresh (7 tests)
├── test_stale_devices.py              # Stale station removal and the grace period (4 tests)
├── test_startup_blocking.py           # First refresh kept off the startup path (6 tests)
├── test_station_sensor_lifecycle.py   # Station sensors made, removed and made again (10 tests)
├── test_integration_simple.py         # Real API tests (2 tests, deselected in CI)
└── test_api_integration.py            # Standalone script, not a pytest module
```

122 tests run in CI. Two more live in `test_integration_simple.py` and are left out by `-k "not integration"`, and `test_api_integration.py` is excluded because it is a script rather than a pytest module.

## Running Tests

### Install Dependencies

```bash
pip install -r requirements-dev.txt
```

### Run All Unit Tests

```bash
PYTHONPATH=. pytest tests/ -v --ignore=tests/test_api_integration.py -k "not integration"
```

Expected output: **122 passed, 2 deselected**

Two flags matter here:

- `--ignore=tests/test_api_integration.py` because that file is a script: it reads `.env` and exits immediately when the credentials are absent, which would abort the run while pytest is still collecting.
- `-k "not integration"` because the two tests in `test_integration_simple.py` call the real API.

### Run the Tests with Coverage

```bash
PYTHONPATH=. pytest tests/ --ignore=tests/test_api_integration.py -k "not integration" \
  --cov=custom_components/ukfuelfinder --cov-report=term-missing --cov-fail-under=90
```

### Run Specific Test Files

```bash
PYTHONPATH=. pytest tests/test_config_flow.py -v
PYTHONPATH=. pytest tests/test_coordinator.py -v
PYTHONPATH=. pytest tests/test_coordinator_metadata.py -v
PYTHONPATH=. pytest tests/test_cheapest_sensor.py -v
PYTHONPATH=. pytest tests/test_sensor.py -v
PYTHONPATH=. pytest tests/test_init.py -v
PYTHONPATH=. pytest tests/test_location.py -v
PYTHONPATH=. pytest tests/test_dynamic_location.py -v
PYTHONPATH=. pytest tests/test_multiple_locations.py -v
PYTHONPATH=. pytest tests/test_extra_decimal.py -v
PYTHONPATH=. pytest tests/test_stale_devices.py -v
PYTHONPATH=. pytest tests/test_stale_data.py -v
PYTHONPATH=. pytest tests/test_startup_blocking.py -v
PYTHONPATH=. pytest tests/test_shared_client.py -v
PYTHONPATH=. pytest tests/test_shared_download_e2e.py -v
PYTHONPATH=. pytest tests/test_station_sensor_lifecycle.py -v
```

### Run Integration Tests (Pytest)

Requires API credentials. These tests are deselected in a normal run:

```bash
export FUEL_FINDER_CLIENT_ID="your_client_id"
export FUEL_FINDER_CLIENT_SECRET="your_client_secret"
PYTHONPATH=. pytest tests/test_integration_simple.py -v -p no:socket
```

Expected output: **2 passed** (or skipped if the credentials are not set)

### Run the Standalone API Script

This one talks to the real API and prints what it finds, so it is run by hand rather than through pytest. It reads `.env` itself:

```bash
python3 tests/test_api_integration.py
```

It searches for stations near a fixed point, prints their prices with how old each price is, checks the metadata fields, and flags any stale price. Use `python3` from the same environment that has `requirements-dev.txt` installed (this repository keeps one in `venv/`).

## Test Coverage

CI fails if coverage of `custom_components/ukfuelfinder` drops below 90%. It currently sits at about 97%.

### Config Flow (test_config_flow.py)
- User setup for both static and dynamic location
- Validation branches and error handling
- Reauthentication and reconfiguration
- A duplicate static entry being refused
- Every setup option reaching the config entry, and being saved on reconfigure

### Coordinator (test_coordinator.py)
- Successful data updates from the API
- Authentication failure handling
- Network error handling and retries

### Coordinator Metadata (test_coordinator_metadata.py)
- Cheapest fuel calculation across stations
- Metadata field population (supermarket, motorway, amenities and the rest)
- Price timestamp storage and handling
- None and empty values falling back to defaults

### Cheapest Sensor (test_cheapest_sensor.py)
- Cheapest price calculation across stations
- Switching station when a cheaper price appears
- Attribute population with the full metadata
- Price timestamp inclusion
- Device info and unique IDs
- Unavailable state handling

### Sensor Platform (test_sensor.py)
- Entity creation, with fuel-type filtering
- State updates with fuel prices
- Attribute population (station details, metadata, timestamps)
- Availability with no data
- Station sensors being turned off, including removing the devices made earlier

### Station Sensor Lifecycle (test_station_sensor_lifecycle.py)
- One sensor per priced fuel type, and none for unselected ones
- A station that turns up on a later update still getting its sensors
- No duplicate sensors on repeat updates
- A station out of range losing its device after two missed updates
- The cheapest sensors surviving that
- A station coming back into range getting its sensors again (issue #41), and the reload workaround for older versions

### Location Manager (test_location.py)
- Static mode: fallback coordinates, start and stop as no-ops
- Dynamic mode: entity coordinates, and the fallbacks for a missing fix, an unavailable entity, an unknown entity and a missing entity
- Listener registration on start and removal on stop
- Debouncing of rapid callbacks
- Both `person.*` and `device_tracker.*` sources

### Dynamic Location (test_dynamic_location.py)
- A person moving, and the stations updating
- Falling back when the tracked person is unavailable
- Debouncing limiting refreshes
- Setting up and unloading a dynamic entry

### Extra Decimal (test_extra_decimal.py)
- The optional third decimal place on prices

### Multiple Locations (test_multiple_locations.py)
- Two static entries on the same client ID

### Init (test_init.py)
- Integration setup and entry loading
- Integration unload and cleanup

### Stale Devices (test_stale_devices.py)
- The two-update grace period for a missing station
- The device being removed once the grace period is spent
- A station reappearing during the grace period
- The cheapest device never being treated as a stale station (issue #29)

### Stale Data (test_stale_data.py)
- The first refresh failing, leaving the sensors unavailable
- A failed refresh keeping the last known price
- The cheapest sensor keeping its price too
- Recovery clearing the stale marker
- The sensors going unavailable once the tolerance is spent
- Every failed refresh reaching the entities
- A timeout counting as a failed refresh

### Startup (test_startup_blocking.py)
- Entry setup returning before the first fetch finishes (issue #31)
- The background first fetch still loading the data
- A failing first fetch leaving the entry set up
- A failed first fetch being retried on the next interval
- Unloading while the first fetch is running

### Shared Client (test_shared_client.py)
- One client for entries on the same client ID
- Separate clients for different client IDs, and for different environments
- The client being kept until the last entry unloads
- Release being idempotent
- Fetches for one credential set being serialised
- A failed refresh not blocking the other entry

### Shared Download (test_shared_download_e2e.py)
- End-to-end against the real library with only HTTP stubbed
- The national dataset downloaded once per credential set, not once per entry
- The second entry reading the first entry's cache
- The last known prices surviving a failed refresh, end to end

### Integration (test_integration_simple.py)
- Real API connectivity
- Station search by location
- Fuel price retrieval
- Data structure validation
- **Note:** deselected in CI, needs credentials

### Standalone API Script (test_api_integration.py)
- Real API calls without pytest-socket in the way
- Location search with metadata verification
- Price timestamp verification and age calculation
- Looking a station up by name near a fixed point
- Stale price identification
- Rate limit testing

## API Credentials Setup

Create a `.env` file in the project root (already gitignored):

```bash
# UK Fuel Finder API Credentials
FUEL_FINDER_CLIENT_ID=your_client_id_here
FUEL_FINDER_CLIENT_SECRET=your_client_secret_here
FUEL_FINDER_ENVIRONMENT=production
```

**Security:** The `.env` file is in `.gitignore` and will NOT be committed to git.

## Test Configuration

Configuration is in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
norecursedirs = [".git", "testing_config", "test_config"]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
markers = [
    "enable_socket: marks tests that require network access",
]

[tool.coverage.run]
source = ["custom_components/ukfuelfinder"]
```

## Mocking

Unit tests isolate the integration from the API:

- `unittest.mock.patch` replaces `ukfuelfinder.FuelFinderClient`. The client is pooled, so patching it there covers every entry on those credentials.
- `pytest-homeassistant-custom-component` supplies the `hass` fixture and `MockConfigEntry`.
- Most tests drive the whole integration (config entry, coordinator and sensor platform), so what they assert on is the real entities and devices Home Assistant makes.

The end-to-end tests stub only `requests.Session.request` and `requests.post`, and run the real library on top of that.

## Continuous Integration

The workflow (`.github/workflows/validate.yml`) runs on every pull request, on pushes to `dev` and `main`, and nightly:

```yaml
- name: Run black
  run: black --check custom_components tests

- name: Run isort
  run: isort --check-only custom_components tests

- name: Run tests
  run: |
    PYTHONPATH=. pytest tests/ -v \
      --ignore=tests/test_api_integration.py -k "not integration" \
      --cov=custom_components/ukfuelfinder --cov-report=term-missing \
      --cov-fail-under=90
```

Expected: **122 passed, 2 deselected**, with the coverage gate of 90% reached (currently about 97%).

Two further jobs run alongside it: `validate-hacs` checks the HACS packaging and `validate-hassfest` checks the Home Assistant manifest and integration structure.

The integration tests and the standalone script are excluded, because they need API credentials and make real network calls.

## Troubleshooting

### ModuleNotFoundError: No module named 'custom_components'

Always use `PYTHONPATH=.` when running tests:
```bash
PYTHONPATH=. pytest tests/ -v
```

### Integration tests are deselected

That is expected: they need credentials. Set them in a `.env` file or in the environment:
```bash
# In .env (recommended)
FUEL_FINDER_CLIENT_ID=your_client_id
FUEL_FINDER_CLIENT_SECRET=your_client_secret
FUEL_FINDER_ENVIRONMENT=production
```

Then either deselect less (`-p no:socket`) or run the standalone script:
```bash
python3 tests/test_api_integration.py
```

### Async warnings

Tests use `asyncio_mode = "auto"` in `pyproject.toml` to handle async properly.

### A test leaves devices or entities behind

Each test gets a fresh `hass`, so registries start empty. If a test needs a device to already exist, it makes one through the device registry, as `test_stale_devices.py` and `test_station_sensor_lifecycle.py` do.
