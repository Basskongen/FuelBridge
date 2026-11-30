"""Config and options flow for FuelBridge.

Stations are found by searching (a place like "Tynset" or a station/brand name).
You can search several times and collect stations from anywhere in one entry.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FuelBridgeApi, FuelBridgeAuthError, FuelBridgeError
from .const import (
    CONF_ADD_MORE,
    CONF_API_KEY,
    CONF_COUNTRIES,
    CONF_FUELS,
    CONF_MAX_AGE_HOURS,
    CONF_QUERY,
    CONF_SCAN_INTERVAL,
    CONF_STATIONS,
    CONF_URL,
    COUNTRIES,
    DEFAULT_FUELS,
    DEFAULT_MAX_AGE_HOURS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FUELS,
)

SEARCH_COUNTRIES = ["NO", "SE", "DK"]

# ---------------------------------------------------------------- shared helpers


def _api(hass: HomeAssistant, url: str, key: str) -> FuelBridgeApi:
    return FuelBridgeApi(async_get_clientsession(hass), url, key)


def _station_label(station: dict[str, Any]) -> str:
    label = station.get("display_name") or f"#{station.get('id')}"
    if station.get("address"):
        label += f" – {station['address']}"
    if station.get("country") and station["country"] != "NO":
        label += f" [{station['country']}]"
    return label


def _selected_text(selected: dict[int, str]) -> str:
    if not selected:
        return "–"
    return "\n".join(f"• {label}" for label in selected.values())


def _search_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_QUERY, default=defaults.get(CONF_QUERY, "")): selector.TextSelector(),
            vol.Required(
                CONF_COUNTRIES, default=defaults.get(CONF_COUNTRIES, SEARCH_COUNTRIES)
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(value=code, label=label)
                        for code, label in COUNTRIES.items()
                    ],
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
        }
    )


def _station_select(stations: list[dict[str, Any]] | dict[int, str]) -> selector.SelectSelector:
    if isinstance(stations, dict):
        options = [selector.SelectOptionDict(value=str(i), label=l) for i, l in stations.items()]
    else:
        options = [
            selector.SelectOptionDict(value=str(s["id"]), label=_station_label(s)) for s in stations
        ]
    return selector.SelectSelector(
        selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
    )


def _pick_schema(results: list[dict[str, Any]], selected: dict[int, str]) -> vol.Schema:
    preselected = [str(s["id"]) for s in results if s["id"] in selected]
    return vol.Schema(
        {
            vol.Optional(CONF_STATIONS, default=preselected): _station_select(results),
            vol.Required(CONF_ADD_MORE, default=False): selector.BooleanSelector(),
        }
    )


def _merge(selected: dict[int, str], results: list[dict[str, Any]], chosen: list[str]) -> None:
    """Apply the ticks from one search result to the running selection."""
    for station in results:
        if str(station["id"]) in chosen:
            selected[station["id"]] = _station_label(station)
        else:
            selected.pop(station["id"], None)


async def _fuel_select(hass: HomeAssistant, api: FuelBridgeApi) -> selector.SelectSelector:
    norwegian = (hass.config.language or "").lower().startswith(("nb", "no", "nn"))
    try:
        fuels = await api.fuels()
    except FuelBridgeError:
        fuels = [{"code": code, "name": code} for code in FUELS]
    options = [
        selector.SelectOptionDict(
            value=f["code"],
            label=(f.get("name_nb") if norwegian else None) or f.get("name") or f["code"],
        )
        for f in fuels
    ]
    return selector.SelectSelector(
        selector.SelectSelectorConfig(options=options, multiple=True, mode=selector.SelectSelectorMode.LIST)
    )


def _number(minimum: int, maximum: int, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum, max=maximum, step=1, unit_of_measurement=unit, mode=selector.NumberSelectorMode.BOX
        )
    )


async def _run_search(
    api: FuelBridgeApi, user_input: dict[str, Any], errors: dict[str, str]
) -> list[dict[str, Any]] | None:
    query = (user_input.get(CONF_QUERY) or "").strip()
    countries = user_input.get(CONF_COUNTRIES) or []
    if len(query) < 2:
        errors[CONF_QUERY] = "query_too_short"
        return None
    if not countries:
        errors[CONF_COUNTRIES] = "no_countries"
        return None
    try:
        results = await api.search(query, countries)
    except FuelBridgeError:
        errors["base"] = "cannot_connect"
        return None
    if not results:
        errors["base"] = "no_stations"
        return None
    return results


# ---------------------------------------------------------------- config flow


class FuelBridgeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connection -> search (repeat) -> fuel types."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._selected: dict[int, str] = {}
        self._results: list[dict[str, Any]] = []
        self._last_search: dict[str, Any] = {}

    def _client(self) -> FuelBridgeApi:
        return _api(self.hass, self._data[CONF_URL], self._data[CONF_API_KEY])

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            key = user_input[CONF_API_KEY].strip()
            try:
                await _api(self.hass, url, key).health()
            except FuelBridgeAuthError:
                errors["base"] = "invalid_auth"
            except FuelBridgeError:
                errors["base"] = "cannot_connect"
            else:
                self._data = {CONF_URL: url, CONF_API_KEY: key}
                return await self.async_step_search()

        schema = vol.Schema(
            {
                vol.Required(CONF_URL): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
                ),
                vol.Required(CONF_API_KEY): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_search(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            results = await _run_search(self._client(), user_input, errors)
            if results is not None:
                self._results, self._last_search = results, user_input
                return await self.async_step_pick()
        return self.async_show_form(
            step_id="search",
            data_schema=_search_schema({CONF_COUNTRIES: self._last_search.get(CONF_COUNTRIES, SEARCH_COUNTRIES)}),
            errors=errors,
            description_placeholders={"selected": _selected_text(self._selected)},
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            _merge(self._selected, self._results, user_input.get(CONF_STATIONS, []))
            if user_input.get(CONF_ADD_MORE):
                return await self.async_step_search()
            if not self._selected:
                errors["base"] = "no_selection"
            else:
                return await self.async_step_fuels()
        return self.async_show_form(
            step_id="pick",
            data_schema=_pick_schema(self._results, self._selected),
            errors=errors,
            description_placeholders={
                "query": self._last_search.get(CONF_QUERY, ""),
                "selected": _selected_text(self._selected),
            },
        )

    async def async_step_fuels(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_FUELS):
                errors[CONF_FUELS] = "no_selection"
            else:
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME) or "FuelBridge",
                    data=self._data,
                    options={
                        CONF_STATIONS: list(self._selected),
                        CONF_FUELS: user_input[CONF_FUELS],
                        CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                        CONF_MAX_AGE_HOURS: DEFAULT_MAX_AGE_HOURS,
                    },
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_FUELS, default=DEFAULT_FUELS): await _fuel_select(self.hass, self._client()),
                vol.Required(CONF_NAME, default="FuelBridge"): selector.TextSelector(),
            }
        )
        return self.async_show_form(
            step_id="fuels",
            data_schema=schema,
            errors=errors,
            description_placeholders={"selected": _selected_text(self._selected)},
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            try:
                await _api(self.hass, entry.data[CONF_URL], key).health()
            except FuelBridgeAuthError:
                errors["base"] = "invalid_auth"
            except FuelBridgeError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: key})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_KEY): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FuelBridgeOptionsFlow()


# ---------------------------------------------------------------- options flow


class FuelBridgeOptionsFlow(OptionsFlow):
    """Untick stations to remove them, search to add more, change fuels and timing."""

    def __init__(self) -> None:
        self._selected: dict[int, str] | None = None
        self._results: list[dict[str, Any]] = []
        self._last_search: dict[str, Any] = {}
        self._pending: dict[str, Any] = {}

    def _client(self) -> FuelBridgeApi:
        data = self.config_entry.data
        return _api(self.hass, data[CONF_URL], data[CONF_API_KEY])

    async def _load_selected(self) -> dict[int, str]:
        ids = [int(s) for s in self.config_entry.options.get(CONF_STATIONS, [])]
        labels = {sid: f"#{sid}" for sid in ids}
        try:
            for station in await self._client().stations(ids):
                labels[station["id"]] = _station_label(station)
        except FuelBridgeError:
            pass
        return labels

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._selected is None:
            self._selected = await self._load_selected()
        errors: dict[str, str] = {}
        options = {**self.config_entry.options, **self._pending}

        if user_input is not None:
            kept = {int(s) for s in user_input.get(CONF_STATIONS, [])}
            self._selected = {sid: lbl for sid, lbl in self._selected.items() if sid in kept}
            self._pending = {
                CONF_FUELS: user_input.get(CONF_FUELS, []),
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                CONF_MAX_AGE_HOURS: int(user_input[CONF_MAX_AGE_HOURS]),
            }
            if user_input.get(CONF_ADD_MORE):
                return await self.async_step_search()
            if not self._selected:
                errors[CONF_STATIONS] = "no_selection"
            elif not self._pending[CONF_FUELS]:
                errors[CONF_FUELS] = "no_selection"
            else:
                return self.async_create_entry(
                    data={
                        **self.config_entry.options,
                        **self._pending,
                        CONF_STATIONS: list(self._selected),
                    }
                )
            options = {**self.config_entry.options, **self._pending}

        schema = vol.Schema(
            {
                vol.Optional(CONF_STATIONS, default=[str(s) for s in self._selected]): _station_select(self._selected),
                vol.Required(CONF_ADD_MORE, default=False): selector.BooleanSelector(),
                vol.Required(CONF_FUELS, default=options.get(CONF_FUELS, DEFAULT_FUELS)): await _fuel_select(
                    self.hass, self._client()
                ),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): _number(1, 60, "min"),
                vol.Required(
                    CONF_MAX_AGE_HOURS, default=options.get(CONF_MAX_AGE_HOURS, DEFAULT_MAX_AGE_HOURS)
                ): _number(1, 720, "h"),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_search(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            results = await _run_search(self._client(), user_input, errors)
            if results is not None:
                self._results, self._last_search = results, user_input
                return await self.async_step_pick()
        return self.async_show_form(
            step_id="search",
            data_schema=_search_schema({CONF_COUNTRIES: self._last_search.get(CONF_COUNTRIES, SEARCH_COUNTRIES)}),
            errors=errors,
            description_placeholders={"selected": _selected_text(self._selected or {})},
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._selected is not None
        if user_input is not None:
            _merge(self._selected, self._results, user_input.get(CONF_STATIONS, []))
            if user_input.get(CONF_ADD_MORE):
                return await self.async_step_search()
            return await self.async_step_init()
        return self.async_show_form(
            step_id="pick",
            data_schema=_pick_schema(self._results, self._selected),
            description_placeholders={
                "query": self._last_search.get(CONF_QUERY, ""),
                "selected": _selected_text(self._selected),
            },
        )
