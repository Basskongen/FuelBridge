"""Small async client for a FuelBridge Worker."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .const import REQUEST_TIMEOUT


class FuelBridgeError(Exception):
    """The bridge could not be reached or answered with an error."""


class FuelBridgeAuthError(FuelBridgeError):
    """The API key was rejected."""


class FuelBridgeApi:
    """Read-only client for the bridge's /v1 API."""

    def __init__(self, session: aiohttp.ClientSession, url: str, api_key: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}

    @property
    def url(self) -> str:
        """Base URL of the bridge."""
        return self._url

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.get(
                    f"{self._url}{path}", params=params, headers=self._headers
                ) as resp:
                    if resp.status == 401:
                        raise FuelBridgeAuthError("API key rejected")
                    if resp.status != 200:
                        raise FuelBridgeError(f"HTTP {resp.status} from {path}")
                    return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise FuelBridgeError(f"Cannot reach bridge: {err}") from err
        except ValueError as err:
            raise FuelBridgeError(f"Invalid answer from {path}") from err

    async def health(self) -> dict[str, Any]:
        """Bridge status."""
        return await self._get("/v1/health")

    async def stations(self, ids: list[int]) -> list[dict[str, Any]]:
        """Selected stations with prices."""
        if not ids:
            return []
        data = await self._get("/v1/stations", {"ids": ",".join(str(i) for i in ids)})
        return data.get("stations", [])

    async def search(self, query: str, countries: list[str]) -> list[dict[str, Any]]:
        """Stations whose brand, name or address match the query."""
        data = await self._get(
            "/v1/search", {"q": query, "countries": ",".join(countries), "limit": 100}
        )
        return data.get("stations", [])

    async def extremes(self, country: str, fuels: list[str], max_age_hours: int) -> dict[str, Any]:
        """Cheapest and most expensive fresh price per fuel across a whole country."""
        data = await self._get(
            "/v1/extremes",
            {"country": country, "fuels": ",".join(fuels), "max_age_hours": max_age_hours},
        )
        return data.get("fuels", {})

    async def fuels(self) -> list[dict[str, Any]]:
        """Known fuel codes with names."""
        data = await self._get("/v1/fuels")
        return data.get("fuels", [])
