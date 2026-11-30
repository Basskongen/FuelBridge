"""Sensors for FuelBridge: prices per station, cheapest per fuel, bridge status."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_FUELS
from .coordinator import FuelBridgeConfigEntry, FuelBridgeCoordinator, parse_time
from .entity import FuelBridgeEntity, fuel_name, hub_device, station_device


async def async_setup_entry(
    hass: HomeAssistant, entry: FuelBridgeConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    fuels: list[str] = entry.options.get(CONF_FUELS, [])
    entities: list[SensorEntity] = []

    for sid in coordinator.station_ids:
        station = coordinator.data.stations.get(sid) or {"id": sid}
        prices = station.get("prices") or {}
        for fuel in fuels:
            if fuel in prices:
                entities.append(FuelPriceSensor(coordinator, sid, fuel))
        entities.append(StationUpdatedSensor(coordinator, sid))

    for fuel in fuels:
        if any(fuel in (s.get("prices") or {}) for s in coordinator.data.stations.values()):
            entities.append(CheapestSensor(coordinator, fuel))

    entities.extend(StatusSensor(coordinator, d) for d in STATUS_SENSORS)
    async_add_entities(entities)


# ---------------------------------------------------------------- prices per station


def _station_attrs(station: dict[str, Any]) -> dict[str, Any]:
    return {
        "station_id": station.get("id"),
        "station": station.get("display_name"),
        "brand": (station.get("brand") or {}).get("name"),
        "address": station.get("address"),
        "country": station.get("country"),
        "latitude": station.get("lat"),
        "longitude": station.get("lon"),
    }


class FuelPriceSensor(FuelBridgeEntity, SensorEntity):
    """Price of one fuel at one station."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FuelBridgeCoordinator, station_id: int, fuel: str) -> None:
        super().__init__(coordinator)
        station = coordinator.data.stations.get(station_id) or {"id": station_id}
        self._sid = station_id
        self._fuel = fuel
        self._attr_translation_key = fuel
        self._attr_unique_id = f"{self.entry.entry_id}_{station_id}_{fuel}"
        self._attr_device_info = station_device(station)
        self._attr_native_unit_of_measurement = f"{station.get('currency') or 'NOK'}/L"
        logo = (station.get("brand") or {}).get("logo")
        if logo:
            self._attr_entity_picture = logo

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.price(self._sid, self._fuel) is not None

    @property
    def native_value(self) -> float | None:
        record = self.coordinator.price(self._sid, self._fuel)
        return record.get("price") if record else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        station = self.coordinator.data.stations.get(self._sid) or {}
        record = self.coordinator.price(self._sid, self._fuel) or {}
        return {
            "reported_at": record.get("reported_at"),
            "age_minutes": record.get("age_minutes"),
            "stale": self.coordinator.is_stale(record),
            "currency": station.get("currency"),
            **_station_attrs(station),
        }


class StationUpdatedSensor(FuelBridgeEntity, SensorEntity):
    """When the newest of the station's chosen prices was reported."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "last_price_update"

    def __init__(self, coordinator: FuelBridgeCoordinator, station_id: int) -> None:
        super().__init__(coordinator)
        station = coordinator.data.stations.get(station_id) or {"id": station_id}
        self._sid = station_id
        self._attr_unique_id = f"{self.entry.entry_id}_{station_id}_last_price_update"
        self._attr_device_info = station_device(station)

    @property
    def native_value(self) -> datetime | None:
        fuels = self.entry.options.get(CONF_FUELS, [])
        times = [
            parse_time(rec.get("reported_at"))
            for fuel in fuels
            if (rec := self.coordinator.price(self._sid, fuel))
        ]
        times = [t for t in times if t]
        return max(times) if times else None


# ---------------------------------------------------------------- cheapest


class CheapestSensor(FuelBridgeEntity, SensorEntity):
    """Cheapest fresh price for one fuel among the chosen stations."""

    _attr_translation_key = "cheapest"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str) -> None:
        super().__init__(coordinator)
        self._fuel = fuel
        self._attr_unique_id = f"{self.entry.entry_id}_cheapest_{fuel}"
        self._attr_device_info = hub_device(self.entry)
        self._attr_translation_placeholders = {"fuel": fuel_name(coordinator.hass, fuel)}
        self._attr_native_unit_of_measurement = f"{self._currency() or 'NOK'}/L"

    def _currency(self) -> str | None:
        """Prices are only compared within one currency: the most common one."""
        currencies = Counter(
            s.get("currency")
            for s in self.coordinator.data.stations.values()
            if self._fuel in (s.get("prices") or {})
        )
        return currencies.most_common(1)[0][0] if currencies else None

    def _ranking(self) -> list[dict[str, Any]]:
        currency = self._currency()
        rows = []
        for station in self.coordinator.data.stations.values():
            record = (station.get("prices") or {}).get(self._fuel)
            if not record or station.get("currency") != currency or self.coordinator.is_stale(record):
                continue
            rows.append(
                {
                    "station": station.get("display_name"),
                    "station_id": station.get("id"),
                    "price": record.get("price"),
                    "reported_at": record.get("reported_at"),
                    "logo": (station.get("brand") or {}).get("logo"),
                }
            )
        return sorted(rows, key=lambda r: r["price"])

    @property
    def available(self) -> bool:
        return super().available and bool(self._ranking())

    @property
    def native_value(self) -> float | None:
        ranking = self._ranking()
        return ranking[0]["price"] if ranking else None

    @property
    def entity_picture(self) -> str | None:
        ranking = self._ranking()
        return ranking[0]["logo"] if ranking else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ranking = self._ranking()
        best = ranking[0] if ranking else {}
        return {
            "station": best.get("station"),
            "station_id": best.get("station_id"),
            "reported_at": best.get("reported_at"),
            "currency": self._currency(),
            "ranking": [
                {k: r[k] for k in ("station", "price", "reported_at")} for r in ranking
            ],
        }


# ---------------------------------------------------------------- bridge status (fail-safe)


def _sync(c: FuelBridgeCoordinator) -> dict[str, Any]:
    return (c.data.health or {}).get("sync") or {}


@dataclass(frozen=True, kw_only=True)
class StatusDescription(SensorEntityDescription):
    """Status sensor with a value function."""

    value_fn: Callable[[FuelBridgeCoordinator], Any]


STATUS_SENSORS: tuple[StatusDescription, ...] = (
    StatusDescription(
        key="sync_last_seen",
        translation_key="sync_last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: parse_time(_sync(c).get("last_seen")),
    ),
    StatusDescription(
        key="sync_last_ok",
        translation_key="sync_last_ok",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: parse_time(_sync(c).get("last_ok")),
    ),
    StatusDescription(
        key="bridge_last_update",
        translation_key="bridge_last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: parse_time((c.data.health or {}).get("last_update_at")),
    ),
    StatusDescription(
        key="last_fetch",
        translation_key="last_fetch",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: c.data.fetched_at,
    ),
    StatusDescription(
        key="session_expires",
        translation_key="session_expires",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: parse_time(_sync(c).get("session_expires")),
    ),
)


class StatusSensor(FuelBridgeEntity, SensorEntity):
    """One fail-safe value from the bridge's health report."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: StatusDescription

    def __init__(self, coordinator: FuelBridgeCoordinator, description: StatusDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self.entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device(self.entry)

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator)


