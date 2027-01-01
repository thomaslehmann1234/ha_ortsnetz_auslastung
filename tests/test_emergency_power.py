"""Optional backup-power reporting never infers an outage from missing data."""

from datetime import datetime
from unittest.mock import patch

import pytest
from homeassistant.core import CoreState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ortsnetz_auslastung import _send
from custom_components.ortsnetz_auslastung.const import CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR, DOMAIN

URL = "https://example.test/v1/measurements"
ENTITY = "binary_sensor.backup_power"


def entry(hass, configured=True):
    hass.state = CoreState.running
    for phase in (1, 2, 3):
        hass.states.async_set(f"sensor.l{phase}", "230", {"unit_of_measurement": "V"})
    data = {"api_url": URL, "latitude": 52.5, "longitude": 13.4,
            **{f"l{phase}_entity": f"sensor.l{phase}" for phase in (1, 2, 3)}}
    if configured:
        data["emergency_power_entity"] = ENTITY
    result = MockConfigEntry(domain=DOMAIN, version=3, data=data)
    result.add_to_hass(hass)
    return result


@pytest.mark.parametrize(("state", "normal", "inverted"), [
    ("on", True, False), ("off", False, True), ("unknown", None, None),
    ("unavailable", None, None), ("unexpected", None, None),
])
@pytest.mark.parametrize("invert", [None, False, True])
async def test_binary_sensor_mapping(hass, aioclient_mock, state, normal, inverted, invert):
    config = entry(hass)
    if invert is not None:
        hass.config_entries.async_update_entry(config, options={CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR: invert})
    expected = inverted if invert else normal
    hass.states.async_set(ENTITY, state)
    aioclient_mock.post(URL, json={})
    await _send(hass, config)
    data = aioclient_mock.mock_calls[-1][2]
    assert data["emergency_power_active"] is expected
    assert data["l1_v"] == (-1 if expected is True else 230)


@pytest.mark.parametrize("state", ["on", "off"])
async def test_known_status_survives_unavailable_or_zero_voltage(hass, aioclient_mock, state):
    config = entry(hass)
    hass.states.async_set(ENTITY, state)
    hass.states.async_set("sensor.l1", "unavailable")
    hass.states.async_set("sensor.l2", "0", {"unit_of_measurement": "V"})
    aioclient_mock.post(URL, json={})
    await _send(hass, config)
    data = aioclient_mock.mock_calls[-1][2]
    assert data["emergency_power_active"] is (state == "on")
    assert [data[f"l{p}_v"] for p in (1, 2, 3)] == [-1, -1, -1]
    assert "grid_frequency_hz" not in data


async def test_legacy_client_omits_flag_and_still_rejects_invalid_voltage(hass, aioclient_mock):
    config = entry(hass, configured=False)
    aioclient_mock.post(URL, json={})
    await _send(hass, config)
    assert "emergency_power_active" not in aioclient_mock.mock_calls[-1][2]
    hass.states.async_set("sensor.l1", "0")
    await _send(hass, config)
    assert aioclient_mock.call_count == 1


async def test_options_selector_is_optional_can_be_cleared_and_keeps_phase_defaults(hass):
    config = entry(hass)
    result = await hass.config_entries.options.async_init(config.entry_id)
    schema = result["data_schema"].schema
    key = next(key for key in schema if key == "emergency_power_entity")
    assert key.description["suggested_value"] == ENTITY
    assert schema[key].config["domain"] == ["sensor", "binary_sensor"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"},
    })
    assert result["data"]["emergency_power_entity"] is None
    assert result["data"]["emergency_power_enabled"] is False
    assert result["data"]["l1_entity"] == "sensor.l1"


@pytest.mark.parametrize("invert", [False, True])
async def test_changes_send_immediately_keep_rapid_reports_distinct_and_unload_listener(hass, aioclient_mock, invert):
    config = entry(hass)
    hass.config_entries.async_update_entry(config, options={CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR: invert})
    grid_state, backup_state = ("on", "off") if invert else ("off", "on")
    hass.states.async_set(ENTITY, grid_state)
    aioclient_mock.post(URL, json={})
    with patch("custom_components.ortsnetz_auslastung.async_track_time_interval") as timer:
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        aioclient_mock.clear_requests()
        aioclient_mock.post(URL, json={})
        hass.states.async_set(ENTITY, backup_state)
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 1
        assert aioclient_mock.mock_calls[-1][2]["emergency_power_active"] is True
        assert aioclient_mock.mock_calls[-1][2]["l1_v"] == -1
        hass.states.async_set(ENTITY, grid_state)
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 2
        assert aioclient_mock.mock_calls[-1][2]["emergency_power_active"] is False
        assert aioclient_mock.mock_calls[-1][2]["l1_v"] == 230
        timestamps = [datetime.fromisoformat(call[2]["observed_at"].replace("Z", "+00:00")) for call in aioclient_mock.mock_calls]
        assert timestamps[1] > timestamps[0]
        hass.states.async_set(ENTITY, grid_state, {"friendly_name": "Changed attributes only"})
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 2
        assert await hass.config_entries.async_unload(config.entry_id)
        hass.states.async_set(ENTITY, backup_state)
        await hass.async_block_till_done()
        assert aioclient_mock.call_count == 2
        assert timer.call_count == 1


@pytest.mark.parametrize("state,expected", [
    ("Island mode", True), ("  ISLAND MODE  ", True), ("Connected", False),
    ("Other state", None), ("unknown", None), ("unavailable", None),
    ("Off Grid (Auto)", None), ("0", None), ("1", None),
])
async def test_generic_status_mapping_has_no_manufacturer_defaults(hass, aioclient_mock, state, expected):
    config = entry(hass)
    hass.config_entries.async_update_entry(config, options={
        "emergency_power_entity": "sensor.backup_status", "emergency_power_enabled": True,
        CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR: True,
        "emergency_power_active_states": ["Island mode"],
        "emergency_power_inactive_states": ["Connected"],
    })
    hass.states.async_set("sensor.backup_status", state)
    aioclient_mock.post(URL, json={})
    await _send(hass, config)
    payload = aioclient_mock.mock_calls[-1][2]
    assert payload["emergency_power_active"] is expected
    assert payload["l1_v"] == (-1 if expected is True else 230)


@pytest.mark.parametrize("state,expected", [
    ("on_grid", False), ("off_grid_auto", True), ("off_grid_manual", True),
    ("unknown", None), ("unavailable", None),
])
async def test_configured_sigenergy_mapping_reports_only_boolean_status(hass, aioclient_mock, state, expected):
    config = entry(hass)
    hass.config_entries.async_update_entry(config, options={
        "emergency_power_entity": "sensor.sigenergy_grid_status",
        "emergency_power_enabled": True,
        "emergency_power_active_states": ["off_grid_auto", "off_grid_manual"],
        "emergency_power_inactive_states": ["on_grid"],
    })
    hass.states.async_set("sensor.sigenergy_grid_status", state)
    aioclient_mock.post(URL, json={})
    await _send(hass, config)
    payload = aioclient_mock.mock_calls[-1][2]
    assert payload["emergency_power_active"] is expected
    assert "grid_available" not in payload
    assert "grid_connection_status" not in payload
    assert [payload[f"l{p}_v"] for p in (1, 2, 3)] == ([-1, -1, -1] if expected is True else [230, 230, 230])


async def test_new_form_has_reporting_off_and_empty_status_lists(hass):
    from custom_components.ortsnetz_auslastung.config_flow import _settings_schema

    schema = _settings_schema(hass, {}).schema
    for name, expected in (("emergency_power_enabled", False),
                           (CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR, False),
                           ("emergency_power_active_states", []),
                           ("emergency_power_inactive_states", [])):
        key = next(key for key in schema if key == name)
        assert key.default() == expected
        if name.endswith("states"):
            assert schema[key].config["options"] == []


async def test_options_default_to_normal_and_save_inversion(hass):
    config = entry(hass)
    form = await hass.config_entries.options.async_init(config.entry_id)
    key = next(key for key in form["data_schema"].schema if key == CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR)
    assert key.default() is False
    await hass.config_entries.options.async_configure(form["flow_id"], {
        "api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"},
        "emergency_power_entity": ENTITY, "emergency_power_enabled": True,
        CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR: True,
    })
    await hass.async_block_till_done()
    assert config.options[CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR] is True
    form = await hass.config_entries.options.async_init(config.entry_id)
    key = next(key for key in form["data_schema"].schema if key == CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR)
    assert key.default() is True


@pytest.mark.parametrize("active,inactive", [
    ([], ["connected"]), (["island"], []),
    (["Island"], [" island "]), (["unknown"], ["connected"]),
    (["island"], ["unavailable"]), ([" "], ["connected"]),
])
async def test_mapping_requires_disjoint_known_states(hass, active, inactive):
    config = entry(hass)
    result = await hass.config_entries.options.async_init(config.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"},
        "emergency_power_enabled": True, "emergency_power_entity": "sensor.backup_status",
        "emergency_power_active_states": active, "emergency_power_inactive_states": inactive,
    })
    assert result["errors"] == {"base": "invalid_emergency_states"}


async def test_ui_can_disable_keep_settings_and_enable_reporting_again(hass, aioclient_mock):
    config = entry(hass)
    values = {"api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"},
              "emergency_power_entity": "sensor.backup_status",
              "emergency_power_active_states": ["Island"],
              "emergency_power_inactive_states": ["Connected"]}
    hass.states.async_set("sensor.backup_status", "Island")
    result = await hass.config_entries.options.async_init(config.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        **values, "emergency_power_enabled": False,
    })
    assert result["data"]["emergency_power_entity"] == "sensor.backup_status"
    assert result["data"]["emergency_power_active_states"] == ["Island"]
    aioclient_mock.post(URL, json={})
    with patch("custom_components.ortsnetz_auslastung.async_track_state_change_event") as listener:
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        listener.assert_not_called()
        assert "emergency_power_active" not in aioclient_mock.mock_calls[-1][2]
        assert aioclient_mock.mock_calls[-1][2]["l1_v"] == 230
    assert await hass.config_entries.async_unload(config.entry_id)
    result = await hass.config_entries.options.async_init(config.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        **values, "emergency_power_enabled": True,
    })
    await _send(hass, config)
    assert aioclient_mock.mock_calls[-1][2]["emergency_power_active"] is True


async def test_status_sensor_changes_are_reported_immediately_and_unmapped_remains_unknown(hass, aioclient_mock):
    config = entry(hass)
    hass.config_entries.async_update_entry(config, options={
        "emergency_power_entity": "sensor.backup_status", "emergency_power_enabled": True,
        "emergency_power_active_states": ["Island"], "emergency_power_inactive_states": ["Connected"],
    })
    hass.states.async_set("sensor.backup_status", "Connected")
    aioclient_mock.post(URL, json={})
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    for state, expected in (("Island", True), ("Transitioning", None), ("Connected", False)):
        hass.states.async_set("sensor.backup_status", state)
        await hass.async_block_till_done()
        assert aioclient_mock.mock_calls[-1][2]["emergency_power_active"] is expected
    assert await hass.config_entries.async_unload(config.entry_id)
