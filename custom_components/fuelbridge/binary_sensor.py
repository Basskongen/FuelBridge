"""Status sensor for FuelBridge: one place that says whether the data can be trusted."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import (
    NEWEST_PRICE_COUNTRY,
    NEWEST_PRICE_HOURS,
    NEWEST_PRICE_STALE,
    SESSION_WARNING,
    SYNC_OK_STALE,
    SYNC_STALE,
)
from .coordinator import FuelBridgeConfigEntry, FuelBridgeCoordinator, parse_time
from .entity import FuelBridgeEntity, hub_device, norwegian


async def async_setup_entry(
    hass: HomeAssistant, entry: FuelBridgeConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([StatusSensor(entry.runtime_data)])


def _ago(when: datetime | None, nb: bool) -> str:
    if when is None:
        return "aldri" if nb else "never"
    return dt_util.as_local(when).strftime("%d.%m %H:%M")


class StatusSensor(FuelBridgeEntity, BinarySensorEntity):
    """Reads "Status: OK" or "Status: Problem", with the reasons as attributes."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "status"

    def __init__(self, coordinator: FuelBridgeCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self.entry.entry_id}_problem"
        self._attr_device_info = hub_device(self.entry)

    @property
    def available(self) -> bool:
        # Must stay available: being unable to reach the bridge IS a problem to report.
        return True

    def _evaluate(self) -> tuple[list[str], list[str]]:
        nb = norwegian(self.hass)
        reasons: list[str] = []
        warnings: list[str] = []
        now = dt_util.utcnow()

        if not self.coordinator.last_update_success or not self.coordinator.data:
            reasons.append("Får ikke kontakt med broen" if nb else "Cannot reach the bridge")
            return reasons, warnings

        health = self.coordinator.data.health or {}
        sync = health.get("sync") or {}

        seen = parse_time(sync.get("last_seen"))
        if seen is None or now - seen > SYNC_STALE:
            reasons.append(
                f"Datakilden har ikke meldt seg siden {_ago(seen, nb)}" if nb
                else f"Data source silent since {_ago(seen, nb)}"
            )

        last_ok = parse_time(sync.get("last_ok"))
        if last_ok is None or now - last_ok > SYNC_OK_STALE:
            reasons.append(
                f"Prisdata ikke hentet siden {_ago(last_ok, nb)}" if nb
                else f"Price data not fetched since {_ago(last_ok, nb)}"
            )

        session = parse_time(sync.get("session_expires"))
        if session is not None:
            if session <= now:
                reasons.append("API-tokenet er utløpt" if nb else "API token expired")
            elif session - now < SESSION_WARNING:
                warnings.append("API-tokenet utløper snart" if nb else "API token expires soon")

        newest = parse_time((health.get("newest_price") or {}).get(NEWEST_PRICE_COUNTRY))
        local_hour = dt_util.now().hour
        if NEWEST_PRICE_HOURS[0] <= local_hour < NEWEST_PRICE_HOURS[1]:
            if newest is None or now - newest > NEWEST_PRICE_STALE:
                reasons.append(
                    f"Ingen nye priser i Norge siden {_ago(newest, nb)} – prisdata kan ha frosset" if nb
                    else f"No new prices in Norway since {_ago(newest, nb)} – price data may be frozen"
                )

        if sync.get("last_error"):
            warnings.append(str(sync["last_error"]))
        return reasons, warnings

    @property
    def is_on(self) -> bool:
        return bool(self._evaluate()[0])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        reasons, warnings = self._evaluate()
        return {"reasons": reasons, "warnings": warnings}
