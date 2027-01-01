"""Store unsent, explicitly observed backup-power transitions per config entry."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

REPLAY_BATCH_SIZE = 20
MAX_EVENT_AGE = timedelta(hours=70)


def _expiry_cutoff() -> datetime:
    return datetime.now(UTC).replace(microsecond=0) - MAX_EVENT_AGE


class EmergencyQueue:
    """Persist status-only events for the configured endpoint and location."""

    def __init__(self, hass: HomeAssistant, entry_id: str, url: str, latitude: float, longitude: float) -> None:
        self.store = self.storage(hass, entry_id)
        self.url = url
        self.location = {"latitude": latitude, "longitude": longitude}
        self._destination = {"url": url, **self.location}
        self.events: list[dict] = []
        self._lock = asyncio.Lock()

    @staticmethod
    def storage(hass: HomeAssistant, entry_id: str) -> Store:
        return Store(hass, 1, f"{DOMAIN}.{entry_id}.emergency", private=True, atomic_writes=True)

    async def async_load(self) -> datetime | None:
        stored = await self.store.async_load()
        if not stored:
            return None
        if stored["destination"] != self._destination:
            # Backlog belongs to the endpoint and location that were configured at capture.
            await self.store.async_remove()
            return None
        self.events = stored["events"]
        await self.async_prune_expired()
        if self.events:
            return datetime.fromisoformat(self.events[-1]["observed_at"])
        return None

    def matches(self, url: str, payload: dict) -> bool:
        return url == self.url and all(payload[key] == value for key, value in self.location.items())

    async def async_add(self, payload: dict) -> None:
        async with self._lock:
            self.events.append({
                "observed_at": payload["observed_at"],
                "emergency_power_active": payload["emergency_power_active"],
            })
            await self._async_save()

    async def async_prune_expired(self) -> None:
        """Remove events beyond the replay horizon from memory and storage."""
        async with self._lock:
            cutoff = _expiry_cutoff()
            remaining = [
                event for event in self.events
                if datetime.fromisoformat(event["observed_at"]) >= cutoff
            ]
            if len(remaining) != len(self.events):
                self.events = remaining
                await self._async_save()

    @staticmethod
    def is_expired(observed_at: str) -> bool:
        return datetime.fromisoformat(observed_at) < _expiry_cutoff()

    async def async_acknowledge(self, observed_at: str) -> None:
        async with self._lock:
            remaining = [event for event in self.events if event["observed_at"] != observed_at]
            if len(remaining) != len(self.events):
                self.events = remaining
                await self._async_save()

    async def _async_save(self) -> None:
        await self.store.async_save({"destination": self._destination, "events": self.events.copy()})
