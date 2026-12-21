# UK Fuel Finder for Home Assistant

<img src="custom_components/ukfuelfinder/brand/icon.png" alt="UK Fuel Finder" width="128">

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)

A Home Assistant custom component that integrates with the UK Government Fuel Finder API to monitor fuel prices at nearby petrol stations.

![UK Fuel Finder integration overview](docs/images/integration-overview.png)

## Features

- 🔍 **Automatic Station Discovery** - Finds fuel stations within your specified radius
- 💰 **Real-time Price Monitoring** - Track fuel prices for multiple fuel types
- 🎯 **Cheapest Fuel Sensors** - Automatically find the cheapest price for each fuel type
- 🏪 **Rich Station Metadata** - Supermarket, motorway, amenities, opening times, and more
- ⚙️ **Fuel Type Filtering** - Choose which fuel types to track
- 📊 **Historical Data** - Graph price trends over time
- 🗺️ **Map Integration** - View stations and cheapest prices on your Home Assistant map
- 🔄 **Automatic Updates** - Configurable update intervals (5-1440 minutes)
- 🔐 **Secure Credential Management** - Easy reauthentication when credentials change
- 🔗 **Shared API Client** - Entries on the same credentials share one OAuth token, one HTTP session and one cache, so the national dataset is downloaded once per refresh
- 🕒 **Stale Data Awareness** - The last known prices survive a brief API outage, marked with `data_stale` and `data_last_updated` (held in memory only — a restart during an outage starts with no prices; see [Entities unavailable](#entities-unavailable))
- ⚙️ **Reconfigurable** - Change location, radius, and fuel types without re-adding

## Supported Fuel Types

- E10 (Unleaded Petrol, 10% ethanol)
- E5 (Premium Unleaded, 5% ethanol)
- B7 (Diesel, 7% biodiesel)
- B7 Standard (Standard Diesel)
- B7 Premium (Premium Diesel)
- LPG (Liquefied Petroleum Gas)

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Go to "Integrations"
3. Click the three dots menu (⋮) in the top right
4. Select "Custom repositories"
5. Add this repository URL: `https://github.com/mretallack/ukfuelfinder-ha`
6. Select "Integration" as the category
7. Click "Add"
8. Find "UK Fuel Finder" in the list and click "Download"
9. Restart Home Assistant

### Manual Installation

1. Copy the `custom_components/ukfuelfinder` directory to your Home Assistant `custom_components` directory
2. Restart Home Assistant

## Configuration

### Prerequisites

- UK Fuel Finder API credentials from [developer.fuel-finder.service.gov.uk](https://www.developer.fuel-finder.service.gov.uk)
- Your home location coordinates (latitude and longitude) OR a person/device tracker entity for dynamic tracking

### Setup

1. Go to **Settings** → **Devices & Services**
2. Click **Add Integration**
3. Search for "UK Fuel Finder"
4. Enter your configuration:
   - **Client ID**: Your API client ID
   - **Client Secret**: Your API client secret
   - **Environment**: Choose "production" or "test"
   - **Location Source**: Choose "Static (manual coordinates)" or select a person/device tracker to follow dynamically
   - **Latitude**: Your location latitude (only shown for static mode)
   - **Longitude**: Your location longitude (only shown for static mode)
   - **Search Radius**: Distance in kilometers (0.1-50 km)
   - **Cheapest Filter Radius**: Only stations within this distance are considered when picking the cheapest price for a fuel type (0.1-50 km). If no station that close sells the fuel, the search radius is used instead
   - **Show Extra Decimal Place**: Show prices to three decimal places instead of two (defaults to off)
   - **Update Interval**: How often to fetch prices (5-1440 minutes)
   - **Fuel Types**: Select which fuel types to track (defaults to all)
   - **Create a Sensor for Every Station**: Turn off to keep only the cheapest sensors, one per fuel type, instead of a sensor for every station and fuel type (defaults to on). Turning it off later through **Reconfigure** removes the station devices already created.

### Dynamic Location Tracking

Instead of a fixed location, you can configure the integration to follow a person or device tracker. This means the nearby stations update automatically based on where you currently are — perfect for finding fuel on the go.

**How it works:**
- Select a `person.*` or `device_tracker.*` entity as your location source during setup
- The integration uses that entity's GPS coordinates to find nearby stations
- When you move, stations are re-filtered to show those near your current position
- No additional API calls are made — location changes just re-filter cached station data
- Updates are debounced (30-second minimum) to avoid excessive recalculation while driving
- If GPS is unavailable (phone off, no signal), it falls back to your Home Assistant home location

**Diagnostic attributes on cheapest sensors (dynamic mode only):**
- `location_source`: The entity being tracked (e.g., `person.mark`)
- `search_latitude`: Current search centre latitude
- `search_longitude`: Current search centre longitude

### Reconfiguration

You can change your settings at any time:

1. Go to **Settings** → **Devices & Services**
2. Find "UK Fuel Finder" and click **Configure**
3. Update any settings (location source, radius, cheapest filter radius, update interval, fuel types, the extra decimal place, and whether to create a sensor for every station)
4. Click **Submit** - the integration will reload with new settings

## Usage

### Station Sensors

The integration creates sensor entities for each fuel type at each station:

- **Entity ID Format**: `sensor.<station_name>_<fuel_type>`
- **State**: Fuel price in pounds (GBP)
- **Unit**: GBP (British Pounds)
- **State Class**: `measurement` (enables long-term statistics)
- **Attributes**:
  - Station name, brand, address
  - Distance from home (km)
  - Latitude/longitude
  - Phone number
  - **Price last updated** - When station last updated price (ISO 8601 format)
  - Is supermarket station
  - Is motorway station
  - Available amenities (toilets, car wash, AdBlue, etc.)
  - Opening times
  - All available fuel types
  - Organization name
  - Closure status
  - **Data freshness** - `data_stale` (`true` when the last refresh failed and the
    price on show came from an earlier one) and `data_last_updated` (when that
    successful refresh happened). Both are in memory only, so a restart during an
    outage starts with no prices to show.

### Cheapest Fuel Sensors

For each selected fuel type, a "cheapest" sensor shows the lowest price in your area:

- **Entity ID Format**: `sensor.cheapest_fuel_prices_cheapest_<fuel_type>` for a static entry, or `sensor.<tracked_name>_cheapest_<fuel_type>` for a dynamic one
- **State**: Lowest price in pounds (GBP)
- **Attributes**: All details of the station with the cheapest price (including price_last_updated)
- **Map Integration**: Shows the cheapest station location on maps
- **Use in Automations**: Navigate to cheapest station, price alerts, etc.

**Example Entities:**

| Entity ID | What it shows |
| --- | --- |
| `sensor.shell_test_road_e10` | E10 at the station called "Shell Test Road" |
| `sensor.shell_test_road_b7_standard` | B7 Standard at that station |
| `sensor.cheapest_fuel_prices_cheapest_e10` | Cheapest E10 near you (static entry) |
| `sensor.mark_cheapest_e10` | Cheapest E10 near `person.mark` (dynamic entry) |

The station part of the ID is the station's own name, lowercased with spaces turned into underscores. Two stations with the same name, or two entries that see the same station, get `_2`, `_3` and so on added to the later one. If you want a tidier ID, rename the entity in **Settings → Devices & Services → Entities**.

### Entities
  - Latitude and longitude
  - Phone number
  - Price in pence (for reference)
  - Fuel type

#### Why `measurement` state class?

Fuel price sensors use `state_class: measurement` instead of `device_class: monetary` to enable **long-term statistics** in Home Assistant. This allows you to:

- View price trends over time in the Statistics card
- Track min/max/average prices per hour
- Create historical price graphs
- Use price data in the Energy dashboard

While fuel prices are monetary values, they represent **current market rates** (measurements) rather than accumulated costs (totals). This classification follows Home Assistant's best practices for rate-based pricing sensors and enables richer data visualization.

### Example Automations

#### Notify when cheapest fuel price drops

```yaml
automation:
  - alias: "Notify when E10 price drops below £1.40"
    trigger:
      - platform: numeric_state
        entity_id: sensor.cheapest_fuel_prices_cheapest_e10
        below: 1.40
    action:
      - service: notify.mobile_app
        data:
          message: >
            E10 now £{{ states('sensor.cheapest_fuel_prices_cheapest_e10') }} at 
            {{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'station_name') }}
            ({{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'distance_km') }}km away)
```

#### Navigate to cheapest station

```yaml
automation:
  - alias: "Navigate to cheapest diesel"
    trigger:
      - platform: state
        entity_id: input_boolean.find_cheap_diesel
        to: "on"
    action:
      - service: notify.mobile_app
        data:
          message: "Navigate to cheapest diesel?"
          data:
            actions:
              - action: "NAVIGATE"
                title: "Navigate"
                uri: >
                  geo:{{ state_attr('sensor.cheapest_fuel_prices_cheapest_b7', 'latitude') }},
                  {{ state_attr('sensor.cheapest_fuel_prices_cheapest_b7', 'longitude') }}
```

#### Alert if supermarket station is cheapest

```yaml
automation:
  - alias: "Alert when supermarket has cheapest fuel"
    trigger:
      - platform: state
        entity_id: sensor.cheapest_fuel_prices_cheapest_e10
    condition:
      - condition: template
        value_template: >
          {{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'is_supermarket') == true }}
    action:
      - service: notify.mobile_app
        data:
          message: >
            Cheapest E10 is at supermarket: 
            {{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'station_name') }}
```

#### Alert for stale prices

```yaml
automation:
  - alias: "Alert when price data is stale"
    trigger:
      - platform: time
        at: "08:00:00"
    condition:
      - condition: template
        value_template: >
          {% set last_updated = state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'price_last_updated') %}
          {% if last_updated %}
            {{ (now() - as_datetime(last_updated)).days > 7 }}
          {% else %}
            false
          {% endif %}
    action:
      - service: notify.mobile_app
        data:
          message: >
            Price at {{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'station_name') }}
            hasn't been updated in over 7 days. May be incorrect.
```

That checks how old the *station's* own price is. To react to the integration's
fetches failing instead, use the `data_stale` attribute, which turns `true` as soon
as a refresh fails:

```yaml
    condition:
      - condition: template
        value_template: "{{ state_attr('sensor.cheapest_fuel_prices_cheapest_e10', 'data_stale') == true }}"
```

### Example Dashboard Card

```yaml
type: entities
title: Nearby Fuel Stations
entities:
  - entity: sensor.shell_test_road_e10
    name: Shell - E10
  - entity: sensor.shell_test_road_b7
    name: Shell - Diesel
  - entity: sensor.tesco_extra_e10
    name: Tesco - E10
```

### Price History Graph

```yaml
type: history-graph
title: Fuel Price Trends
entities:
  - sensor.shell_test_road_e10
  - sensor.tesco_extra_e10
hours_to_show: 168
```

### Displaying Stations on the Map

Fuel stations can be displayed on the Home Assistant map with gas station icons (⛽). Add them to a map card:

**UI Method:**
1. Edit your map card (or create a new one)
2. Click "Add Entity"
3. Select a fuel price sensor (e.g., `sensor.shell_test_road_e10`)
4. Set "Label mode" to "Icon"
5. Uncheck "Focus" (prevents zooming to the station)
6. Repeat for other stations

**YAML Method:**
```yaml
type: map
entities:
  - entity: sensor.shell_test_road_e10
    label_mode: icon
    focus: false
  - entity: sensor.shell_test_road_b7
    label_mode: icon
    focus: false
  - entity: sensor.tesco_extra_e10
    label_mode: icon
    focus: false
```

The stations will appear on the map with gas station icons at their actual locations.

## Multiple Instances

You can add multiple UK Fuel Finder entries with the same API credentials:
- One **static** entry (e.g., monitoring stations near home)
- Multiple **dynamic** entries (e.g., tracking different family members)

Each entry gets its own **cheapest** sensors, named after that entry's own location: the tracked person or device for a dynamic entry, `Cheapest Fuel Prices` for a static one. **Station** sensors are named after the station itself, so two entries that see the same station want the same entity ID — the later one gets `_2` appended.

An entity ID is assigned once, when the entity is first registered, and Home Assistant keeps it from then on: restarts and upgrades do not re-derive it, so the ID a sensor has today is the ID it keeps. A `_2` suffix only appears when a *new* entity is registered and the ID it would derive is already taken, which happens in two cases:

- adding another entry on the same credentials that sees the same stations, or
- deleting and re-adding a config entry — its sensors are created fresh and derive their IDs again.

The **cheapest** sensors never collide, because they are named after the entry's own location rather than after a station. If you do want a different ID, rename the sensor in *Settings → Devices & Services → Entities*: the rename sticks and its history follows it. Home Assistant moves the sensor's long-term statistics across too, unless a statistic already exists under the ID you are renaming it to, in which case the move is skipped and the statistics graph can show a gap.

Entries that share the same API credentials also share a single API client, and so
share one OAuth token, one HTTP session and one cache. The national dataset is
downloaded once per refresh: when two entries refresh at the same time, the second
one is served from the shared cache instead of downloading again. This keeps you
well inside the API's rate limits and avoids the HTTP 403 errors that two
independent clients could trigger against one set of credentials.

If a refresh fails, the last known prices stay on show and are marked with
`data_stale: true` and `data_last_updated`. Once more than 3 refreshes in a row
have failed (on the 4th failure) the sensors go unavailable again, and they come
back by themselves as soon as a refresh succeeds. These last known prices are
held **in memory only**, so restarting Home Assistant during an outage starts with
no prices to show until the next successful fetch.

**Note for upgraders:** Entries created before v1.6.0 keep the sensor entity IDs they already have, so your existing dashboards, automations and history continue to work without changes. Their unique IDs are unchanged too.

## Troubleshooting

### Integration won't load

- Check Home Assistant logs for errors
- Verify API credentials are correct
- Ensure the `ukfuelfinder` Python library is installed

### No stations found

- Increase your search radius
- Verify location coordinates are correct
- Check if fuel stations exist in your area using the [Fuel Finder website](https://www.fuel-finder.service.gov.uk)

### Authentication errors

- Your credentials may have expired or been revoked
- Click the "Fix" button on the integration card to reauthenticate
- Verify your credentials at the [developer portal](https://www.developer.fuel-finder.service.gov.uk)

### Entities unavailable

- Check your internet connection
- Verify the API service is operational
- Check Home Assistant logs for specific error messages
- The integration will automatically retry on the next update cycle

After a failed refresh the sensors keep showing the last known prices, marked with
`data_stale: true`, rather than blanking out. If more than 3 refreshes in a row
fail the sensors do go unavailable, and they recover on their own at the first
successful refresh. The last known prices are held in memory only, so a restart
during an outage also leaves the sensors unavailable until a refresh succeeds. If
they stay unavailable, check `data_last_updated` and the logs — see
[Authentication errors](#authentication-errors) if the API is rejecting your
credentials.

### Changing settings

- To change location, radius, or update interval: Click "Configure" on the integration card
- To change API credentials: Click "Fix" when authentication fails, or remove and re-add the integration

## Data Attribution

Data provided by the UK Government Fuel Finder service under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

## Testing

### Running Tests

The integration includes comprehensive unit and integration tests.

**Install test dependencies:**
```bash
pip install -r requirements-dev.txt
```

**Run all unit tests:**
```bash
pytest tests/ -v --ignore=tests/test_api_integration.py -k "not integration"
```

`tests/test_api_integration.py` is a standalone script rather than a pytest module — it exits immediately when API credentials are absent — so it is excluded from the test run.

**Run the tests with a coverage report:**
```bash
pytest tests/ --ignore=tests/test_api_integration.py -k "not integration" \
  --cov=custom_components/ukfuelfinder --cov-report=term-missing
```

**Run specific test files:**
```bash
pytest tests/test_config_flow.py -v
pytest tests/test_coordinator.py -v
pytest tests/test_sensor.py -v
pytest tests/test_init.py -v
pytest tests/test_shared_client.py -v
pytest tests/test_shared_download_e2e.py -v
pytest tests/test_stale_data.py -v
pytest tests/test_startup_blocking.py -v
pytest tests/test_station_sensor_lifecycle.py -v
```

The full list of test files, and what each one covers, is in [TESTING.md](TESTING.md).

**Run integration tests (requires API credentials):**
```bash
export FUEL_FINDER_CLIENT_ID="your_client_id"
export FUEL_FINDER_CLIENT_SECRET="your_client_secret"
pytest tests/test_integration_simple.py -v
```

### Test Coverage

CI runs the suite on Python 3.13 and fails the build if coverage of `custom_components/ukfuelfinder` drops below 90%. It currently sits at about 97%.

- **Config Flow**: User setup (static and dynamic), reauthentication, reconfiguration, and the validation branches
- **Coordinator**: API polling, error handling, auth failures, stale-device cleanup
- **Sensors**: Entity creation, state updates, attributes, availability, cheapest-price selection
- **Station sensors**: One sensor per priced fuel type, the device removed after two missed updates, and the sensors being made again when a station comes back
- **Location**: Static and dynamic coordinate resolution, the fallbacks, and debouncing
- **Shared client**: One API client per credential set, separate clients for different client IDs or environments, reference counting across unload, and serialised fetches
- **Shared download**: End-to-end tests against the real `ukfuelfinder` library with only HTTP stubbed, proving the national dataset is downloaded once per credential set and the second entry reads the first entry's cache
- **Stale data**: Last known prices kept through a failed refresh, `data_stale` set and cleared, sensors going unavailable once the tolerance is spent
- **Startup**: Entry setup returning before the first fetch finishes, and a failing first fetch being retried
- **Integration**: Setup, unload, entry management
- **API Integration**: Real API calls, data validation (run separately, needs credentials)

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests for new functionality
5. Submit a pull request

## Release Procedure

To create a new release:

1. **Update version in manifest.json:**
   ```bash
   # Edit custom_components/ukfuelfinder/manifest.json
   # Change "version": "x.y.z" to new version
   ```

2. **Update CHANGELOG.md:**
   - Add new version section with date
   - Document all changes under Added/Changed/Fixed/Removed

3. **Commit version bump:**
   ```bash
   git add custom_components/ukfuelfinder/manifest.json CHANGELOG.md
   git commit -m "Release: Bump version to x.y.z"
   ```

4. **Create annotated tag:**
   ```bash
   git tag -a vx.y.z -m "Release vx.y.z

   Brief description of changes.
   See CHANGELOG.md for full details."
   ```

5. **Push the release:**

   `main` is protected, so the release goes up as a branch and a pull request:

   ```bash
   git push origin release/x.y.z
   gh pr create --base main --head release/x.y.z --title "Release x.y.z"
   ```

   Once the pull request is merged, push the tag:

   ```bash
   git push origin vx.y.z
   ```

6. **Create GitHub Release:**
   - Go to GitHub repository → Releases → Draft a new release
   - Select the tag (vx.y.z)
   - Copy relevant CHANGELOG section to release notes
   - Publish release

## Support

- **Issues**: [GitHub Issues](https://github.com/mretallack/ukfuelfinder-ha/issues)
- **API Support**: [Contact Fuel Finder Team](https://www.developer.fuel-finder.service.gov.uk/contact-us)

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Acknowledgments

- Uses the [ukfuelfinder](https://github.com/mretallack/ukfuelfinder) Python library
- Data provided by the UK Government Fuel Finder service
- Fuel pump icon by [Freepik - Flaticon](https://www.flaticon.com/free-icon/fuel-pump_3815878)
