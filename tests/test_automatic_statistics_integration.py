"""Exercise the state listeners, options and regular HTTP reports."""

import asyncio
import json
from datetime import datetime, timedelta, UTC
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.core import CoreState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ortsnetz_auslastung.const import CONF_AUTO_STATISTICS, DOMAIN

URL = "https://example.test/v1/measurements"


async def _flush(hass):
    await hass.async_block_till_done()
    for _ in range(5):
        await asyncio.sleep(0)


async def _setup(hass, aioclient_mock, timer, **overrides):
    hass.state = CoreState.running
    for entity in ("sensor.l1", "sensor.l2", "sensor.l3"):
        hass.states.async_set(entity, "230", {"unit_of_measurement": "V"})
    hass.states.async_set("sensor.hz", "50", {"unit_of_measurement": "Hz"})
    aioclient_mock.post(URL, json={})
    entry = MockConfigEntry(domain=DOMAIN, version=3, data={
        "api_url": URL, "latitude": 52.5, "longitude": 13.4,
        "l1_entity": "sensor.l1", "l2_entity": "sensor.l2", "l3_entity": "-1",
        "grid_frequency_entity": "sensor.hz", CONF_AUTO_STATISTICS: True, **overrides,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _flush(hass)
    assert timer.call_count == 1
    assert aioclient_mock.call_count == 1
    assert "l1_v_avg" not in aioclient_mock.mock_calls[-1][2]
    return entry


async def _tick(hass, aioclient_mock, timer):
    timer.call_args.args[1](datetime.now(UTC))
    await _flush(hass)
    return aioclient_mock.mock_calls[-1][2]


async def test_reports_use_changed_and_unchanged_states_and_convert_units(hass, aioclient_mock):
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        entry = await _setup(hass, aioclient_mock, timer)
        for value in (230000, 240000, 240000, 220000):
            hass.states.async_set("sensor.l1", str(value), {"unit_of_measurement": "mV"})
            await _flush(hass)
        for value in (49990, 50010):
            hass.states.async_set("sensor.hz", str(value), {"unit_of_measurement": "mHz"})
            await _flush(hass)
        hass.states.async_set("sensor.l2", "231", {"unit_of_measurement": "V"})
        hass.states.async_set("sensor.l3", "245", {"unit_of_measurement": "V"})
        await _flush(hass)
        payload = await _tick(hass, aioclient_mock, timer)
        assert payload["l1_v_min"] == 220
        assert payload["l1_v_avg"] == 232.5
        assert payload["l1_v_max"] == 240
        assert payload["l2_v_avg"] == 231
        assert "l3_v_min" not in payload
        assert payload["grid_frequency_hz_min"] == pytest.approx(49.99)
        assert payload["grid_frequency_hz_avg"] == pytest.approx(50)
        assert payload["grid_frequency_hz_max"] == pytest.approx(50.01)
        assert CONF_AUTO_STATISTICS not in payload
        assert "l1_v_avg" not in await _tick(hass, aioclient_mock, timer)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_invalid_source_reports_are_ignored_and_manual_group_is_unchanged(hass, aioclient_mock):
    hass.states.async_set("sensor.manual", "222", {"unit_of_measurement": "V"})
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        entry = await _setup(hass, aioclient_mock, timer, l1_v_min_entity="sensor.manual")
        for value in ("unknown", "nan", "0", "149", "301", "234"):
            hass.states.async_set("sensor.l2", value, {"unit_of_measurement": "V"})
            await _flush(hass)
        hass.states.async_set("sensor.l1", "240", {"unit_of_measurement": "V"})
        hass.states.async_set("sensor.hz", "50.01", {"unit_of_measurement": "Hz"})
        hass.states.async_set("sensor.hz", "unavailable")
        await _flush(hass)
        payload = await _tick(hass, aioclient_mock, timer)
        assert payload["l1_v_min"] == 222
        assert "l1_v_avg" not in payload
        assert payload["l2_v_min"] == payload["l2_v_max"] == 234
        assert "grid_frequency_hz_min" not in payload
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_queued_upload_keeps_the_interval_end_measurement(hass, aioclient_mock):
    boundary = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=5)
    delayed = boundary + timedelta(seconds=20)
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        entry = await _setup(hass, aioclient_mock, timer)
        hass.states.async_set("sensor.l1", "230", {"unit_of_measurement": "V"})
        await _flush(hass)
        async with entry.runtime_data["send_lock"]:
            timer.call_args.args[1](boundary)
            await _flush(hass)
            assert aioclient_mock.call_count == 1
            hass.states.async_set("sensor.l1", "245", {"unit_of_measurement": "V"})
            await _flush(hass)
        with patch("custom_components.ortsnetz_auslastung.datetime", wraps=datetime) as clock:
            clock.now.return_value = delayed
            await _flush(hass)

        payload = aioclient_mock.mock_calls[-1][2]
        assert payload["observed_at"] == boundary.isoformat().replace("+00:00", "Z")
        assert payload["l1_v"] == payload["l1_v_min"] == payload["l1_v_avg"] == payload["l1_v_max"] == 230

        timer.call_args.args[1](boundary + timedelta(minutes=5))
        await _flush(hass)
        payload = aioclient_mock.mock_calls[-1][2]
        assert payload["l1_v"] == payload["l1_v_min"] == payload["l1_v_avg"] == payload["l1_v_max"] == 245
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_backup_transition_does_not_send_or_reuse_partial_statistics(hass, aioclient_mock):
    hass.states.async_set("binary_sensor.backup", "off")
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        entry = await _setup(hass, aioclient_mock, timer, emergency_power_entity="binary_sensor.backup")
        for status in ("on", "off"):
            hass.states.async_set("sensor.l1", "245")
            hass.states.async_set("binary_sensor.backup", status)
            await _flush(hass)
            assert "l1_v_avg" not in aioclient_mock.mock_calls[-1][2]
        assert "l1_v_avg" not in await _tick(hass, aioclient_mock, timer)
        hass.states.async_set("sensor.l1", "231")
        await _flush(hass)
        assert (await _tick(hass, aioclient_mock, timer))["l1_v_avg"] == 231
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_disabled_setting_does_not_register_statistics_listeners(hass, aioclient_mock):
    with (patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer,
          patch("custom_components.ortsnetz_auslastung.async_track_state_report_event") as listener):
        entry = await _setup(hass, aioclient_mock, timer, auto_statistics=False)
        listener.assert_not_called()
        hass.states.async_set("sensor.l1", "240")
        await _flush(hass)
        assert "l1_v_avg" not in await _tick(hass, aioclient_mock, timer)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_and_options_switch_defaults_and_persists(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    switch = next(key for key in result["data_schema"].schema if key == CONF_AUTO_STATISTICS)
    assert switch.default() is False
    form = {"api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"}}
    with patch("custom_components.ortsnetz_auslastung.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, CONF_AUTO_STATISTICS: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_AUTO_STATISTICS] is True
    entry = result["result"]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    switch = next(key for key in result["data_schema"].schema if key == CONF_AUTO_STATISTICS)
    assert switch.default() is True
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**form, CONF_AUTO_STATISTICS: False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_AUTO_STATISTICS] is False


@pytest.mark.parametrize("language", ["de", "en"])
def test_switch_translated_in_setup_and_options(language):
    path = Path(__file__).parents[1] / "custom_components" / DOMAIN / "translations" / f"{language}.json"
    translations = json.loads(path.read_text())
    for area, step in (("config", "user"), ("options", "init")):
        translated = translations[area]["step"][step]
        assert CONF_AUTO_STATISTICS in translated["data"]
        assert CONF_AUTO_STATISTICS in translated["data_description"]


async def test_reload_discards_unfinished_interval_and_keeps_regular_timer(hass, aioclient_mock):
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        entry = await _setup(hass, aioclient_mock, timer)
        hass.states.async_set("sensor.l1", "250")
        await _flush(hass)
        assert aioclient_mock.call_count == 1
        assert await hass.config_entries.async_reload(entry.entry_id)
        await _flush(hass)
        assert aioclient_mock.call_count == 2
        assert "l1_v_avg" not in aioclient_mock.mock_calls[-1][2]
        assert timer.call_count == 2
        hass.states.async_set("sensor.l1", "231")
        await _flush(hass)
        payload = await _tick(hass, aioclient_mock, timer)
        assert payload["l1_v_min"] == payload["l1_v_avg"] == payload["l1_v_max"] == 231
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass.states.async_set("sensor.l1", "240")
        await _flush(hass)
        assert aioclient_mock.call_count == 3
