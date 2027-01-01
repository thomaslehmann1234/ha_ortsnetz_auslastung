"""Backup-power transitions survive a reload and follow the current upload."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.ortsnetz_auslastung import _send
from custom_components.ortsnetz_auslastung.emergency_queue import EmergencyQueue
from tests.test_emergency_power import ENTITY, URL, entry

HEALTHY = {
    "status": {"l1": "green", "l2": "green", "l3": "green", "overall": "green"},
    "storage_recommendation": "charge",
}


async def _start(hass, config, aioclient_mock):
    hass.states.async_set(ENTITY, "off")
    aioclient_mock.post(URL, json=HEALTHY)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    aioclient_mock.clear_requests()


async def _change(hass, state):
    hass.states.async_set(ENTITY, state)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_offline_transitions_survive_reload_and_follow_live_status(hass, aioclient_mock, freezer, hass_storage):
    config = entry(hass)
    await _start(hass, config, aioclient_mock)

    async def offline(method, url, data):
        raise aiohttp.ClientConnectionError()

    aioclient_mock.post(URL, side_effect=offline)
    with patch("custom_components.ortsnetz_auslastung.asyncio.sleep"):
        freezer.tick(timedelta(minutes=1))
        started_at = datetime.now(UTC).replace(microsecond=0)
        await _change(hass, "on")
        freezer.tick(timedelta(hours=1))
        await _change(hass, "unavailable")
        freezer.tick(timedelta(hours=1))
        ended_at = datetime.now(UTC).replace(microsecond=0)
        await _change(hass, "off")

    previous_queue = config.runtime_data["emergency_queue"]
    assert hass_storage[previous_queue.store.key]["data"]["events"] == previous_queue.events
    assert len(previous_queue.events) == 2
    assert await hass.config_entries.async_unload(config.entry_id)
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, json=HEALTHY)
    freezer.tick(timedelta(minutes=1))
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    live, start, end = [call[2] for call in aioclient_mock.mock_calls]
    assert config.runtime_data["emergency_queue"] is not previous_queue
    assert live["emergency_power_active"] is False
    assert live["l1_v"] == 230
    assert datetime.fromisoformat(live["observed_at"]) > ended_at
    for report, timestamp, active in ((start, started_at, True), (end, ended_at, False)):
        assert report == {
            "latitude": 52.5, "longitude": 13.4,
            "observed_at": timestamp.isoformat().replace("+00:00", "Z"),
            "emergency_power_active": active, "l1_v": -1, "l2_v": -1, "l3_v": -1,
        }
    assert config.runtime_data["emergency_queue"].events == []
    assert await hass.config_entries.async_unload(config.entry_id)
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, json=HEALTHY)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1


async def test_failed_replay_resumes_without_resending_acknowledged_events(hass, aioclient_mock, freezer):
    config = entry(hass)
    await _start(hass, config, aioclient_mock)
    aioclient_mock.post(URL, status=503)
    with patch("custom_components.ortsnetz_auslastung.asyncio.sleep"):
        freezer.tick(timedelta(minutes=1))
        await _change(hass, "on")
        freezer.tick(timedelta(minutes=1))
        await _change(hass, "off")
    pending = config.runtime_data["emergency_queue"].events.copy()

    replies = iter([(202, HEALTHY), (202, {}), (503, {})])

    async def respond(method, url, data):
        status, response = next(replies)
        return AiohttpClientMockResponse(method, url, status=status, json=response)

    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, side_effect=respond)
    freezer.tick(timedelta(minutes=5))
    await _send(hass, config)
    live, first, failed = [call[2] for call in aioclient_mock.mock_calls]
    assert live["l1_v"] == 230 and live["emergency_power_active"] is False
    assert first["observed_at"] == pending[0]["observed_at"]
    assert failed["observed_at"] == pending[1]["observed_at"]
    assert config.runtime_data["emergency_queue"].events == [pending[1]]
    assert hass.states.get("sensor.grid_voltage_status").state == "normal"

    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, json=HEALTHY)
    freezer.tick(timedelta(minutes=5))
    await _send(hass, config)
    live, replayed = [call[2] for call in aioclient_mock.mock_calls]
    assert live["l1_v"] == 230 and live["emergency_power_active"] is False
    assert replayed["observed_at"] == failed["observed_at"]
    assert config.runtime_data["emergency_queue"].events == []


async def test_short_retry_sends_current_status_before_older_transition(hass, aioclient_mock, freezer):
    config = entry(hass)
    await _start(hass, config, aioclient_mock)
    first_request = True

    async def respond(method, url, data):
        nonlocal first_request
        if first_request:
            first_request = False
            # The grid returns while the first POST is failing.
            freezer.tick(timedelta(minutes=1))
            hass.states.async_set(ENTITY, "off")
            raise aiohttp.ClientConnectionError()
        return AiohttpClientMockResponse(method, url, json=HEALTHY)

    aioclient_mock.post(URL, side_effect=respond)
    freezer.tick(timedelta(minutes=1))
    with patch("custom_components.ortsnetz_auslastung.asyncio.sleep"):
        await _change(hass, "on")
    failed, current, replayed, *_ = [call[2] for call in aioclient_mock.mock_calls]
    assert current["emergency_power_active"] is False and current["l1_v"] == 230
    assert replayed["emergency_power_active"] is True
    assert replayed["observed_at"] == failed["observed_at"]
    assert config.runtime_data["emergency_queue"].events == []


async def test_backlog_is_not_sent_to_a_changed_location(hass, aioclient_mock):
    config = entry(hass)
    await _start(hass, config, aioclient_mock)
    aioclient_mock.post(URL, status=503)
    with patch("custom_components.ortsnetz_auslastung.asyncio.sleep"):
        await _change(hass, "on")
    assert config.runtime_data["emergency_queue"].events
    assert await hass.config_entries.async_unload(config.entry_id)

    hass.config_entries.async_update_entry(config, options={"latitude": 51.5})
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, json=HEALTHY)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][2]["latitude"] == 51.5
    assert config.runtime_data["emergency_queue"].events == []


@pytest.mark.parametrize("reload_before_send", [False, True])
async def test_events_older_than_70_hours_are_persistently_pruned(
    hass, aioclient_mock, freezer, hass_storage, reload_before_send,
):
    config = entry(hass)
    await _start(hass, config, aioclient_mock)
    queue = config.runtime_data["emergency_queue"]

    now = datetime.now(UTC).replace(microsecond=0)
    cutoff = now - timedelta(hours=70)
    boundary = {"observed_at": cutoff.isoformat().replace("+00:00", "Z"), "emergency_power_active": False}
    await queue.async_add({
        "observed_at": (cutoff - timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
        "emergency_power_active": True,
    })
    await queue.async_add(boundary)

    if reload_before_send:
        assert await hass.config_entries.async_unload(config.entry_id)
        loaded = EmergencyQueue(hass, config.entry_id, URL, 52.5, 13.4)
        assert await loaded.async_load() == cutoff
        assert hass_storage[loaded.store.key]["data"]["events"] == [boundary]

    async def respond(method, url, data):
        # The expired event must also be gone from storage before the first POST.
        assert hass_storage[queue.store.key]["data"]["events"] == [boundary]
        return AiohttpClientMockResponse(method, url, json=HEALTHY)

    aioclient_mock.post(URL, side_effect=respond)
    if reload_before_send:
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    else:
        await _send(hass, config)
    live, replayed = [call[2] for call in aioclient_mock.mock_calls]
    assert live["l1_v"] == 230
    assert replayed["observed_at"] == boundary["observed_at"]
    assert hass_storage[queue.store.key]["data"]["events"] == []
