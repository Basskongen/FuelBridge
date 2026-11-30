"""Sensors for FuelBridge: prices per station, cheapest per fuel, bridge status."""

from __future__ import annotations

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
from .entity import FuelBridgeEntity, cheapest_device, fuel_name, hub_device, price_unit, station_device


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
                entities.append(FuelUpdatedSensor(coordinator, sid, fuel))

    # One "cheapest" device per country, with price + station per fuel,
    # only where chosen stations in that country sell the fuel
    countries = sorted({s.get("country") for s in coordinator.data.stations.values() if s.get("country")})
    for country in countries:
        for fuel in fuels:
            if any(
                s.get("country") == country and fuel in (s.get("prices") or {})
                for s in coordinator.data.stations.values()
            ):
                entities.append(CheapestSensor(coordinator, fuel, country))
                entities.append(CheapestStationSensor(coordinator, fuel, country))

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
        self._attr_native_unit_of_measurement = price_unit(station.get("country"))

    def _stale(self) -> bool:
        return self.coordinator.is_stale(self.coordinator.price(self._sid, self._fuel))

    @property
    def entity_picture(self) -> str | None:
        """Brand logo, or none when the price is old so the warning icon shows instead."""
        if self._stale():
            return None
        station = self.coordinator.data.stations.get(self._sid) or {}
        return (station.get("brand") or {}).get("logo")

    @property
    def icon(self) -> str | None:
        return "mdi:clock-alert-outline" if self._stale() else None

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


class FuelUpdatedSensor(FuelBridgeEntity, SensorEntity):
    """When one fuel's price at one station was last reported, e.g. "Bensin 95 sist oppdatert"."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "fuel_updated"

    def __init__(self, coordinator: FuelBridgeCoordinator, station_id: int, fuel: str) -> None:
        super().__init__(coordinator)
        station = coordinator.data.stations.get(station_id) or {"id": station_id}
        self._sid = station_id
        self._fuel = fuel
        self._attr_unique_id = f"{self.entry.entry_id}_{station_id}_{fuel}_updated"
        self._attr_device_info = station_device(station)
        self._attr_translation_placeholders = {"fuel": fuel_name(coordinator.hass, fuel)}

    @property
    def native_value(self) -> datetime | None:
        record = self.coordinator.price(self._sid, self._fuel)
        return parse_time(record.get("reported_at")) if record else None


# ---------------------------------------------------------------- cheapest


def _cheapest_id(entry_id: str, fuel: str, country: str) -> str:
    # Norway keeps the original id (no country suffix) so existing entity ids stay
    return f"{entry_id}_cheapest_{fuel}" + ("" if country == "NO" else f"_{country.lower()}")


class _CheapestBase(FuelBridgeEntity, SensorEntity):
    """Shared ranking for the per-country "Billigste <land>" device."""

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, country: str) -> None:
        super().__init__(coordinator)
        self._fuel = fuel
        self._country = country
        self._attr_device_info = cheapest_device(coordinator.hass, self.entry, country)

    def _ranking(self) -> list[dict[str, Any]]:
        rows = []
        for station in self.coordinator.data.stations.values():
            record = (station.get("prices") or {}).get(self._fuel)
            if not record or station.get("country") != self._country or self.coordinator.is_stale(record):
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
    def entity_picture(self) -> str | None:
        ranking = self._ranking()
        return ranking[0]["logo"] if ranking else None


class CheapestSensor(_CheapestBase):
    """Cheapest fresh price for one fuel in one country, named just by the fuel ("Bensin 95")."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, country: str) -> None:
        super().__init__(coordinator, fuel, country)
        self._attr_translation_key = fuel
        self._attr_unique_id = _cheapest_id(self.entry.entry_id, fuel, country)
        self._attr_native_unit_of_measurement = price_unit(country)

    @property
    def native_value(self) -> float | None:
        ranking = self._ranking()
        return ranking[0]["price"] if ranking else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ranking = self._ranking()
        best = ranking[0] if ranking else {}
        return {
            "station": best.get("station"),
            "station_id": best.get("station_id"),
            "reported_at": best.get("reported_at"),
            "ranking": [
                {k: r[k] for k in ("station", "price", "reported_at")} for r in ranking
            ],
        }


class CheapestStationSensor(_CheapestBase):
    """Which station has the cheapest price, e.g. "Bensin 95 stasjon" = "Driv Tylldal"."""

    _attr_translation_key = "cheapest_station"

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, country: str) -> None:
        super().__init__(coordinator, fuel, country)
        self._attr_unique_id = _cheapest_id(self.entry.entry_id, fuel, country) + "_station"
        self._attr_translation_placeholders = {"fuel": fuel_name(coordinator.hass, fuel)}

    @property
    def native_value(self) -> str | None:
        ranking = self._ranking()
        return ranking[0]["station"] if ranking else None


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


