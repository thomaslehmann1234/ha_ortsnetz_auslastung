"""Frozen sensors of a dead meter must not be sent as current measurements."""

from datetime import timedelta

import pytest
from homeassistant.core import CoreState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ortsnetz_auslastung import _send
from custom_components.ortsnetz_auslastung.const import DOMAIN

URL = "https://example.test/v1/measurements"
STATUS = "sensor.grid_voltage_status"
OK = {"status": {"l1": "green", "l2": "green", "l3": "green", "overall": "green"}, "storage_recommendation": "none"}
VALUES = {"sensor.l1": ("230", "V"), "sensor.l2": ("231", "V"), "sensor.l3": ("229", "V"), "sensor.frequency": ("50.01", "Hz")}


def _report(hass, *entity_ids):
    """Report the same value again, as polling integrations do."""
    for entity_id in entity_ids:
        value, unit = VALUES[entity_id]
        hass.states.async_set(entity_id, value, {"unit_of_measurement": unit})


async def _setup(hass, aioclient_mock, options=None, **extra):
    """Set up the entry and wait for its first upload with fresh values."""
    hass.state = CoreState.running
    _report(hass, *VALUES)
    aioclient_mock.post(URL, json=OK)
    entry = MockConfigEntry(domain=DOMAIN, version=3, options={"max_age_minutes": 180} if options is None else options, data={
        "api_url": URL, "latitude": 52.5, "longitude": 13.4,
        "l1_entity": "sensor.l1", "l2_entity": "sensor.l2", "l3_entity": "sensor.l3",
        "grid_frequency_entity": "sensor.frequency", **extra,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 1
    return entry


async def _payload(hass, aioclient_mock, entry):
    """Send once and return the payload, or None if nothing was sent."""
    count = aioclient_mock.call_count
    await _send(hass, entry)
    await hass.async_block_till_done()
    return aioclient_mock.mock_calls[-1][2] if aioclient_mock.call_count > count else None


def _voltages(payload):
    return tuple(payload[key] for key in ("l1_v", "l2_v", "l3_v"))


async def test_dead_meter_stops_uploads_with_a_single_warning(hass, aioclient_mock, freezer, caplog):
    entry = await _setup(hass, aioclient_mock)
    assert hass.states.get(STATUS).state == "normal"
    freezer.tick(timedelta(hours=12))
    for _ in range(3):
        assert await _payload(hass, aioclient_mock, entry) is None
        freezer.tick(timedelta(minutes=5))
    assert hass.states.get(STATUS).state == "unavailable"
    assert caplog.text.count("sendet keine Spannungswerte") == 1
    assert "180 Minuten" in caplog.text
    assert "sensor.l1, sensor.l2, sensor.l3" in caplog.text

    _report(hass, *VALUES)
    assert _voltages(await _payload(hass, aioclient_mock, entry)) == (230, 231, 229)
    assert hass.states.get(STATUS).state == "normal"
    freezer.tick(timedelta(hours=12))
    assert await _payload(hass, aioclient_mock, entry) is None
    assert caplog.text.count("sendet keine Spannungswerte") == 2


@pytest.mark.parametrize(("options", "minutes", "sent"), [
    ({}, 60 * 24 * 30, True),
    ({"max_age_minutes": 180}, 180, True), ({"max_age_minutes": 180}, 181, False),
    ({"max_age_minutes": 15}, 15, True), ({"max_age_minutes": 15}, 16, False),
    ({"max_age_minutes": 0}, 60 * 24 * 30, True),
])
async def test_existing_entries_stay_disabled_and_explicit_limits_apply(hass, aioclient_mock, freezer, options, minutes, sent):
    entry = await _setup(hass, aioclient_mock, options)
    freezer.tick(timedelta(minutes=minutes))
    payload = await _payload(hass, aioclient_mock, entry)
    assert (payload is not None) is sent
    if sent:
        assert _voltages(payload) == (230, 231, 229)
        assert payload["grid_frequency_hz"] == 50.01


async def test_unchanged_but_reported_values_are_current(hass, aioclient_mock, freezer):
    entry = await _setup(hass, aioclient_mock)
    freezer.tick(timedelta(hours=12))
    _report(hass, *VALUES)
    state = hass.states.get("sensor.l1")
    assert state.last_reported - state.last_updated == timedelta(hours=12)
    payload = await _payload(hass, aioclient_mock, entry)
    assert _voltages(payload) == (230, 231, 229)
    assert payload["grid_frequency_hz"] == 50.01


@pytest.mark.parametrize("registered", [False, True])
async def test_a_fresh_phase_does_not_hide_stale_independent_sources(
    hass, aioclient_mock, freezer, caplog, registered,
):
    if registered:
        source = MockConfigEntry(domain="mqtt")
        source.add_to_hass(hass)
        devices = dr.async_get(hass)
        registry = er.async_get(hass)
        for name in ("l1", "l2", "l3"):
            device = devices.async_get_or_create(
                config_entry_id=source.entry_id, identifiers={("mqtt", name)},
            )
            registry.async_get_or_create(
                "sensor", "mqtt", name, suggested_object_id=name,
                config_entry=source, device_id=device.id,
            )
    entry = await _setup(hass, aioclient_mock)
    freezer.tick(timedelta(hours=12))
    _report(hass, "sensor.l2")
    assert await _payload(hass, aioclient_mock, entry) is None
    assert "sensor.l1, sensor.l3" in caplog.text
    _report(hass, "sensor.l1", "sensor.l3")
    assert _voltages(await _payload(hass, aioclient_mock, entry)) == (230, 231, 229)


async def test_excluded_phases_do_not_count_as_reporting(hass, aioclient_mock, freezer):
    entry = await _setup(hass, aioclient_mock, l2_entity="-1")
    freezer.tick(timedelta(hours=12))
    hass.states.async_set("sensor.l3", "-1", {"unit_of_measurement": "V"})
    assert await _payload(hass, aioclient_mock, entry) is None
    _report(hass, "sensor.l1")
    assert _voltages(await _payload(hass, aioclient_mock, entry)) == (230, -1, -1)


async def test_only_an_old_frequency_is_omitted(hass, aioclient_mock, freezer, caplog):
    hass.states.async_set("sensor.frequency_average", "50", {"unit_of_measurement": "Hz"})
    entry = await _setup(hass, aioclient_mock, grid_frequency_hz_avg_entity="sensor.frequency_average")
    freezer.tick(timedelta(hours=12))
    _report(hass, "sensor.l1", "sensor.l2", "sensor.l3")
    for _ in range(2):
        payload = await _payload(hass, aioclient_mock, entry)
        assert _voltages(payload) == (230, 231, 229)
        assert "grid_frequency_hz" not in payload
        assert "grid_frequency_hz_avg" not in payload
    assert caplog.text.count("sendet keine Netzfrequenz") == 1
    _report(hass, "sensor.frequency")
    assert (await _payload(hass, aioclient_mock, entry))["grid_frequency_hz"] == 50.01


@pytest.mark.parametrize(("platform", "category", "reading", "unit", "sent"), [
    ("mqtt", None, "1234", "W", True),
    ("mqtt", None, "-1", "W", True),
    ("mqtt", None, "unavailable", "W", False),
    ("mqtt", None, "unknown", "W", False),
    ("mqtt", None, "NaN", "W", False),
    ("mqtt", None, "-1", "V", False),
    ("mqtt", None, "999", "V", False),
    ("mqtt", None, "60", "Hz", False),
    ("mqtt", er.EntityCategory.DIAGNOSTIC, "1234", "W", False),
    ("utility_meter", None, "1234", "W", False),
])
async def test_other_measurements_of_the_device_are_a_sign_of_life(hass, aioclient_mock, freezer, platform, category, reading, unit, sent):
    """MQTT sensors do not report unchanged values again, e.g. a rounded voltage at night."""
    source = MockConfigEntry(domain="mqtt")
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("mqtt", "meter")})
    registry = er.async_get(hass)
    for name in ("l1", "l2", "l3", "frequency"):
        registry.async_get_or_create("sensor", "mqtt", name, suggested_object_id=name,
                                     config_entry=source, device_id=device.id)
    registry.async_get_or_create("sensor", platform, "other", suggested_object_id="other", config_entry=source,
                                 device_id=device.id, entity_category=category)
    entry = await _setup(hass, aioclient_mock)
    freezer.tick(timedelta(hours=12))
    hass.states.async_set("sensor.other", reading, {"unit_of_measurement": unit})
    payload = await _payload(hass, aioclient_mock, entry)
    assert (payload is not None) is sent
    if sent:
        assert _voltages(payload) == (230, 231, 229)
        assert payload["grid_frequency_hz"] == 50.01


async def test_slow_optional_sensors_are_not_checked(hass, aioclient_mock, freezer):
    hass.states.async_set("sensor.forecast", "12.5", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.soc", "100", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.power", "0", {"unit_of_measurement": "W"})
    entry = await _setup(hass, aioclient_mock, plant_capacity_kwp=10, pv_forecast_entity="sensor.forecast",
                         battery_soc_percent_entity="sensor.soc", grid_power_w_entity="sensor.power")
    freezer.tick(timedelta(hours=12))
    _report(hass, *VALUES)
    payload = await _payload(hass, aioclient_mock, entry)
    assert (payload["pv_forecast_kwh"], payload["battery_soc_percent"], payload["grid_power_w"]) == (12.5, 100, 0)


@pytest.mark.parametrize(("state", "active"), [("off", False), ("on", True)])
async def test_backup_power_status_is_still_reported_without_old_voltages(hass, aioclient_mock, freezer, caplog, state, active):
    hass.states.async_set("binary_sensor.backup_power", state)
    entry = await _setup(hass, aioclient_mock, emergency_power_entity="binary_sensor.backup_power")
    freezer.tick(timedelta(hours=12))
    payload = await _payload(hass, aioclient_mock, entry)
    assert payload["emergency_power_active"] is active
    assert _voltages(payload) == (-1, -1, -1)
    assert "grid_frequency_hz" not in payload
    assert caplog.text.count("sendet keine Spannungswerte") == (0 if active else 1)


async def test_unavailable_phase_keeps_its_own_message(hass, aioclient_mock, freezer, caplog):
    entry = await _setup(hass, aioclient_mock)
    hass.states.async_set("sensor.l1", "unavailable")
    assert await _payload(hass, aioclient_mock, entry) is None
    assert "Spannungssensor für Ortsnetz-Auslastung ist nicht verfügbar" in caplog.text
    assert "sendet keine Spannungswerte" not in caplog.text


async def test_new_setup_offers_180_minute_default(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    key = next(key for key in result["data_schema"].schema if key == "max_age_minutes")
    assert key.default() == 180


async def test_options_flow_offers_default_and_stores_changes(hass, aioclient_mock):
    entry = await _setup(hass, aioclient_mock, options={})
    form = {"api_url": URL, "phase_voltages": {"l1_entity": "sensor.l1"}}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    key = next(key for key in result["data_schema"].schema if key == "max_age_minutes")
    assert key.default() == 0
    for invalid in (-1, 1441):
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(result["flow_id"], {**form, "max_age_minutes": invalid})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**form, "max_age_minutes": 15})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["max_age_minutes"] == 15
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    key = next(key for key in result["data_schema"].schema if key == "max_age_minutes")
    assert key.default() == 15
