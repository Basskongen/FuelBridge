"""Data update coordinator for FuelBridge."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FuelBridgeApi, FuelBridgeAuthError, FuelBridgeError
from .const import (
    CONF_MAX_AGE_HOURS,
    CONF_NATIONAL_FUELS,
    CONF_SCAN_INTERVAL,
    CONF_STATIONS,
    DEFAULT_MAX_AGE_HOURS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    NATIONAL_COUNTRY,
)

_LOGGER = logging.getLogger(__name__)

type FuelBridgeConfigEntry = ConfigEntry[FuelBridgeCoordinator]


def parse_time(value: Any) -> datetime | None:
    """ISO string from the bridge -> aware datetime."""
    if not value:
        return None
    parsed = dt_util.parse_datetime(str(value))
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


@dataclass
class FuelBridgeData:
    """Everything the entities need from one update."""

    stations: dict[int, dict[str, Any]] = field(default_factory=dict)
    health: dict[str, Any] = field(default_factory=dict)
    national: dict[str, Any] = field(default_factory=dict)
    fetched_at: datetime | None = None


class FuelBridgeCoordinator(DataUpdateCoordinator[FuelBridgeData]):
    """Fetch selected stations and bridge health in one go."""

    config_entry: FuelBridgeConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: FuelBridgeConfigEntry, api: FuelBridgeApi
    ) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(minutes=minutes),
        )
        self.api = api
        self.station_ids: list[int] = [int(s) for s in entry.options.get(CONF_STATIONS, [])]
        self.max_age_hours = int(entry.options.get(CONF_MAX_AGE_HOURS, DEFAULT_MAX_AGE_HOURS))
        self.max_age = timedelta(hours=self.max_age_hours)
        self.national_fuels: list[str] = list(entry.options.get(CONF_NATIONAL_FUELS, []))

    async def _async_update_data(self) -> FuelBridgeData:
        try:
            stations = await self.api.stations(self.station_ids)
            health = await self.api.health()
            national = (
                await self.api.extremes(NATIONAL_COUNTRY, self.national_fuels, self.max_age_hours)
                if self.national_fuels
                else {}
            )
        except FuelBridgeAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FuelBridgeError as err:
            raise UpdateFailed(str(err)) from err
        return FuelBridgeData(
            stations={int(s["id"]): s for s in stations},
            health=health,
            national=national,
            fetched_at=dt_util.utcnow(),
        )

    def price(self, station_id: int, fuel: str) -> dict[str, Any] | None:
        """Price record for a station/fuel, or None."""
        station = self.data.stations.get(station_id) if self.data else None
        if not station:
            return None
        return (station.get("prices") or {}).get(fuel)

    def is_stale(self, record: dict[str, Any] | None) -> bool:
        """True when a price is older than the configured max age."""
        if not record:
            return True
        reported = parse_time(record.get("reported_at"))
        return reported is None or dt_util.utcnow() - reported > self.max_age
