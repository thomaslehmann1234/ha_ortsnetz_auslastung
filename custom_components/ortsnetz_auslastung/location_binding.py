"""Keep a server-issued measurement point binding across Home Assistant restarts."""

from __future__ import annotations

import hashlib
import logging
import re

from aiohttp import ClientSession
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_TOKEN_PATTERN = re.compile(r"([A-Za-z0-9_-]{1,128})\.[A-Za-z0-9_-]{1,128}")


def write_token_public_id(token: str) -> str | None:
    match = _TOKEN_PATTERN.fullmatch(token)
    return match[1] if match else None


def _binding_fields(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    public_id = value.get("public_id")
    if not isinstance(public_id, str) or not 1 <= len(public_id) <= 128:
        return None
    binding = {"public_id": public_id}
    for key, limit in (("latitude", 90), ("longitude", 180)):
        coordinate = value.get(key)
        if (
            type(coordinate) not in (int, float)
            or not -limit <= coordinate <= limit
            or coordinate != round(coordinate, 3)
        ):
            return None
        binding[key] = coordinate
    return binding


class LocationBinding:
    """Bind the saved endpoint and configured coordinates to one existing point."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, url: str, latitude: float, longitude: float, token: str,
    ) -> None:
        self._store = self.storage(hass, entry_id)
        self._destination = [url, latitude, longitude]
        self._binding = None
        self._public_id = write_token_public_id(token)
        self._credential_id = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self.headers = {"Authorization": f"Bearer {token}"}

    @staticmethod
    def storage(hass: HomeAssistant, entry_id: str) -> Store:
        return Store(hass, 1, f"{DOMAIN}.{entry_id}.location_binding", private=True, atomic_writes=True)

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if (
            isinstance(stored, dict)
            and stored.get("destination") == self._destination
            and stored.get("credential_id") == self._credential_id
        ):
            binding = _binding_fields(stored.get("binding"))
            if binding and binding["public_id"] == self._public_id:
                self._binding = binding

    async def async_prepare_upload(
        self, session: ClientSession, url: str, payload: dict,
    ) -> tuple[str, dict] | None:
        if [url, payload["latitude"], payload["longitude"]] != self._destination or self._public_id is None:
            return None
        if self._binding is None:
            position = {"latitude": payload["latitude"], "longitude": payload["longitude"]}
            async with session.post(
                f"{url}/binding", json=position, headers=self.headers, timeout=10, allow_redirects=False,
            ) as response:
                if response.status != 200:
                    _LOGGER.warning("Ortsnetz-Auslastung: Standortzuordnung fehlgeschlagen (HTTP %s)", response.status)
                    return None
                try:
                    binding = _binding_fields(await response.json(content_type=None))
                except ValueError:
                    binding = None
            if binding is None or binding["public_id"] != self._public_id:
                _LOGGER.warning("Ortsnetz-Auslastung: API lieferte keine passende Standortzuordnung")
                return None
            await self._store.async_save({
                "destination": self._destination, "credential_id": self._credential_id, "binding": binding,
            })
            self._binding = binding
        return f"{url}/bound", {**payload, **self._binding}
