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

from .const import CONF_FUELS, NATIONAL_COUNTRY
from .coordinator import FuelBridgeConfigEntry, FuelBridgeCoordinator, parse_time
from .entity import (
    FuelBridgeEntity,
    cheapest_device,
    fuel_name,
    hub_device,
    national_device,
    norwegian,
    price_unit,
    station_device,
)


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

    # Cheapest, most expensive and the gap between them across the whole country
    for fuel in coordinator.national_fuels:
        entities.append(NationalPriceSensor(coordinator, fuel, "cheapest"))
        entities.append(NationalPriceSensor(coordinator, fuel, "most_expensive"))
        entities.append(NationalUpdatedSensor(coordinator, fuel, "cheapest"))
        entities.append(NationalUpdatedSensor(coordinator, fuel, "most_expensive"))
        entities.append(NationalStationSensor(coordinator, fuel, "cheapest"))
        entities.append(NationalStationSensor(coordinator, fuel, "most_expensive"))
        entities.append(NationalSpreadSensor(coordinator, fuel))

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


# ---------------------------------------------------------------- whole country


class _NationalBase(FuelBridgeEntity, SensorEntity):
    """Shared parts for the "Hele Norge" device; the device name covers "in the whole country"."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str) -> None:
        super().__init__(coordinator)
        self._fuel = fuel
        self._attr_device_info = national_device(coordinator.hass, self.entry)
        self._attr_native_unit_of_measurement = price_unit(NATIONAL_COUNTRY)

    def _end(self, side: str) -> dict[str, Any] | None:
        return ((self.coordinator.data.national or {}).get(self._fuel) or {}).get(side)


class NationalPriceSensor(_NationalBase):
    """Cheapest or most expensive fresh price in the whole country, with the station."""

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, side: str) -> None:
        super().__init__(coordinator, fuel)
        self._side = side
        self._attr_unique_id = f"{self.entry.entry_id}_national_{fuel}_{side}"
        self._attr_name = _national_name(coordinator, fuel, side)

    @property
    def available(self) -> bool:
        return super().available and self._end(self._side) is not None

    @property
    def native_value(self) -> float | None:
        end = self._end(self._side)
        return end.get("price") if end else None

    @property
    def entity_picture(self) -> str | None:
        end = self._end(self._side) or {}
        return (end.get("brand") or {}).get("logo")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        end = self._end(self._side) or {}
        return {"reported_at": end.get("reported_at"), **_station_attrs(end)}


def _national_name(coordinator: FuelBridgeCoordinator, fuel: str, side: str) -> str:
    """E.g. "Billigst Bensin 95" (shown under the "Hele Norge" device)."""
    hass = coordinator.hass
    if norwegian(hass):
        word = "Billigst" if side == "cheapest" else "Dyrest"
    else:
        word = "Cheapest" if side == "cheapest" else "Most expensive"
    return f"{word} {fuel_name(hass, fuel)}"


class NationalUpdatedSensor(FuelBridgeEntity, SensorEntity):
    """When the cheapest/most expensive price in the whole country was reported."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, side: str) -> None:
        super().__init__(coordinator)
        self._fuel = fuel
        self._side = side
        self._attr_unique_id = f"{self.entry.entry_id}_national_{fuel}_{side}_updated"
        self._attr_device_info = national_device(coordinator.hass, self.entry)
        suffix = "sist oppdatert" if norwegian(coordinator.hass) else "last updated"
        self._attr_name = f"{_national_name(coordinator, fuel, side)} {suffix}"

    def _end(self) -> dict[str, Any] | None:
        return ((self.coordinator.data.national or {}).get(self._fuel) or {}).get(self._side)

    @property
    def available(self) -> bool:
        return super().available and self._end() is not None

    @property
    def native_value(self) -> datetime | None:
        end = self._end()
        return parse_time(end.get("reported_at")) if end else None


class NationalStationSensor(FuelBridgeEntity, SensorEntity):
    """Which station has the cheapest/most expensive price in the whole country, e.g. "Dyrest Diesel stasjon"."""

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str, side: str) -> None:
        super().__init__(coordinator)
        self._fuel = fuel
        self._side = side
        self._attr_unique_id = f"{self.entry.entry_id}_national_{fuel}_{side}_station"
        self._attr_device_info = national_device(coordinator.hass, self.entry)
        suffix = "stasjon" if norwegian(coordinator.hass) else "station"
        self._attr_name = f"{_national_name(coordinator, fuel, side)} {suffix}"

    def _end(self) -> dict[str, Any] | None:
        return ((self.coordinator.data.national or {}).get(self._fuel) or {}).get(self._side)

    @property
    def available(self) -> bool:
        return super().available and self._end() is not None

    @property
    def native_value(self) -> str | None:
        end = self._end()
        return end.get("display_name") if end else None

    @property
    def entity_picture(self) -> str | None:
        end = self._end() or {}
        return (end.get("brand") or {}).get("logo")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        end = self._end() or {}
        return {"price": end.get("price"), "reported_at": end.get("reported_at"), **_station_attrs(end)}


class NationalSpreadSensor(_NationalBase):
    """Most expensive minus cheapest in the whole country, e.g. "Prisforskjell Diesel" = 4.80."""

    _attr_icon = "mdi:arrow-expand-vertical"

    def __init__(self, coordinator: FuelBridgeCoordinator, fuel: str) -> None:
        super().__init__(coordinator, fuel)
        self._attr_unique_id = f"{self.entry.entry_id}_national_{fuel}_spread"
        hass = coordinator.hass
        word = "Prisforskjell" if norwegian(hass) else "Price gap"
        self._attr_name = f"{word} {fuel_name(hass, fuel)}"

    @property
    def available(self) -> bool:
        return super().available and None not in (self._end("cheapest"), self._end("most_expensive"))

    @property
    def native_value(self) -> float | None:
        low, high = self._end("cheapest"), self._end("most_expensive")
        if not low or not high:
            return None
        return round(high["price"] - low["price"], 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        low = self._end("cheapest") or {}
        high = self._end("most_expensive") or {}
        return {
            "cheapest_price": low.get("price"),
            "cheapest_station": low.get("display_name"),
            "most_expensive_price": high.get("price"),
            "most_expensive_station": high.get("display_name"),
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


