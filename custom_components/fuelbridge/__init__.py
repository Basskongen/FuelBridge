"""FuelBridge: fuel prices from a FuelBridge Worker into Home Assistant."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FuelBridgeApi
from .const import (
    CONF_API_KEY,
    CONF_MAX_AGE_HOURS,
    CONF_NATIONAL_FUELS,
    CONF_URL,
    DEFAULT_MAX_AGE_HOURS,
    DOMAIN,
    OLD_DEFAULT_MAX_AGE_HOURS,
)
from .coordinator import FuelBridgeConfigEntry, FuelBridgeCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> bool:
    api = FuelBridgeApi(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_API_KEY])
    coordinator = FuelBridgeCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    _remove_unselected_stations(hass, entry, coordinator.station_ids)
    if not entry.options.get(CONF_NATIONAL_FUELS):
        _remove_device(hass, f"national_{entry.entry_id}")

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _remove_stale_entities(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> bool:
    """1.1 -> 1.2: the old 72 h default for "ignore prices older than" becomes 24 h."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        options = dict(entry.options)
        if options.get(CONF_MAX_AGE_HOURS, OLD_DEFAULT_MAX_AGE_HOURS) == OLD_DEFAULT_MAX_AGE_HOURS:
            options[CONF_MAX_AGE_HOURS] = DEFAULT_MAX_AGE_HOURS
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_unselected_stations(
    hass: HomeAssistant, entry: FuelBridgeConfigEntry, station_ids: list[int]
) -> None:
    """Remove station devices that are no longer chosen in this entry."""
    keep = {f"station_{sid}" for sid in station_ids}
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        idents = {i[1] for i in device.identifiers if i[0] == DOMAIN}
        if any(i.startswith("station_") for i in idents) and not idents & keep:
            registry.async_remove_device(device.id)


def _remove_device(hass: HomeAssistant, identifier: str) -> None:
    registry = dr.async_get(hass)
    device = registry.async_get_device(identifiers={(DOMAIN, identifier)})
    if device:
        registry.async_remove_device(device.id)


def _remove_stale_entities(hass: HomeAssistant, entry: FuelBridgeConfigEntry) -> None:
    """Remove registry entries this entry no longer provides (e.g. after an update or option change)."""
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if ent.disabled_by is not None:
            continue
        state = hass.states.get(ent.entity_id)
        if state is None or state.attributes.get("restored"):
            registry.async_remove(ent.entity_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: FuelBridgeConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow removing a station device from the UI."""
    return True
