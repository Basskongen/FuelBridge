"""Shared entity helpers for FuelBridge."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, FUEL_NAMES, NATIONAL_COUNTRY
from .coordinator import FuelBridgeConfigEntry, FuelBridgeCoordinator


def norwegian(hass: HomeAssistant) -> bool:
    """True when Home Assistant runs in Norwegian."""
    return (hass.config.language or "").lower().startswith(("nb", "no", "nn"))


def fuel_name(hass: HomeAssistant, fuel: str) -> str:
    """Localized fuel name for name placeholders."""
    en, nb = FUEL_NAMES.get(fuel, (fuel, fuel))
    return nb if norwegian(hass) else en


_COUNTRY_NAMES = {"NO": ("Norway", "Norge"), "SE": ("Sweden", "Sverige"), "DK": ("Denmark", "Danmark"), "FI": ("Finland", "Finland")}
_PRICE_UNITS = {"NO": "kr/l", "SE": "SEK/L", "DK": "DKK/L", "FI": "EUR/L"}


def country_name(hass: HomeAssistant, country: str) -> str:
    """Localized country name for name placeholders."""
    en, nb = _COUNTRY_NAMES.get(country, (country, country))
    return nb if norwegian(hass) else en


def price_unit(country: str | None) -> str:
    """Unit shown on prices: kr/l for Norway, CURRENCY/L for the others."""
    return _PRICE_UNITS.get(country or "NO", "kr/l")


def hub_device(entry: FuelBridgeConfigEntry) -> DeviceInfo:
    """The per-entry device holding status entities."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"hub_{entry.entry_id}")},
        name=entry.title,
        manufacturer="FuelBridge",
        model="Bridge",
        entry_type=DeviceEntryType.SERVICE,
    )


def cheapest_device(hass: HomeAssistant, entry: FuelBridgeConfigEntry, country: str) -> DeviceInfo:
    """One device per country with the cheapest of the chosen stations, e.g. "Mine billigste (NO)"."""
    prefix = "Mine billigste" if norwegian(hass) else "My cheapest"
    return DeviceInfo(
        identifiers={(DOMAIN, f"cheapest_{entry.entry_id}_{country}")},
        name=f"{prefix} ({country.upper()})",
        manufacturer="FuelBridge",
        model="Cheapest",
        entry_type=DeviceEntryType.SERVICE,
    )


def national_device(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> DeviceInfo:
    """Device holding cheapest/most expensive in the whole country, e.g. "Hele Norge"."""
    name = f"Hele {country_name(hass, NATIONAL_COUNTRY)}" if norwegian(hass) else f"All of {country_name(hass, NATIONAL_COUNTRY)}"
    return DeviceInfo(
        identifiers={(DOMAIN, f"national_{entry.entry_id}")},
        name=name,
        manufacturer="FuelBridge",
        model="Nationwide",
        entry_type=DeviceEntryType.SERVICE,
    )


def station_device(station: dict[str, Any]) -> DeviceInfo:
    """One device per fuel station."""
    brand = (station.get("brand") or {}).get("name")
    return DeviceInfo(
        identifiers={(DOMAIN, f"station_{station['id']}")},
        name=station.get("display_name") or f"Station {station['id']}",
        manufacturer=brand or "Independent",
        model=f"Fuel station ({station.get('country', '?')})",
    )


class FuelBridgeEntity(CoordinatorEntity[FuelBridgeCoordinator]):
    """Base entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FuelBridgeCoordinator) -> None:
        super().__init__(coordinator)
        self.entry = coordinator.config_entry
