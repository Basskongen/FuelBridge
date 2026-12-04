"""Constants for FuelBridge."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "fuelbridge"

CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_QUERY = "query"
CONF_STATIONS = "stations"
CONF_FUELS = "fuels"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_MAX_AGE_HOURS = "max_age_hours"
CONF_NATIONAL_FUELS = "national_fuels"

DEFAULT_SCAN_INTERVAL = 5  # minutes
DEFAULT_MAX_AGE_HOURS = 24
OLD_DEFAULT_MAX_AGE_HOURS = 72  # default before 0.1.4, migrated to 24
DEFAULT_FUELS = ["diesel", "petrol_95"]

# Searches always cover all countries; the search text decides what is found.
SEARCH_COUNTRIES = ["NO", "SE", "DK", "FI"]

# Country for the "cheapest and most expensive in the whole country" sensors.
NATIONAL_COUNTRY = "NO"

# Fuel codes delivered by the bridge (entity names come from translations).
FUELS = [
    "diesel",
    "petrol_95",
    "petrol_98",
    "petrol_92",
    "petrol_100",
    "dyed_diesel",
    "diesel_en590",
    "hvo100",
    "e85",
]

# Used in entity name placeholders: code -> (English, Norwegian)
FUEL_NAMES = {
    "diesel": ("Diesel", "Diesel"),
    "petrol_95": ("Petrol 95", "Bensin 95"),
    "petrol_98": ("Petrol 98", "Bensin 98"),
    "petrol_92": ("Petrol 92", "Bensin 92"),
    "petrol_100": ("Petrol 100", "Bensin 100"),
    "dyed_diesel": ("Dyed diesel", "Farget diesel"),
    "diesel_en590": ("Diesel EN590", "Diesel EN590"),
    "hvo100": ("HVO100", "HVO100"),
    "e85": ("E85", "E85"),
}

REQUEST_TIMEOUT = 20

# Status thresholds
SYNC_STALE = timedelta(minutes=30)       # data source has not reported
SYNC_OK_STALE = timedelta(minutes=45)    # no successful price fetch
SESSION_WARNING = timedelta(hours=1)     # API token about to expire
NEWEST_PRICE_STALE = timedelta(hours=2)
NEWEST_PRICE_COUNTRY = "NO"  # busiest country, used for the "price data frozen" check
NEWEST_PRICE_HOURS = (6, 23)  # only judge during these local hours
