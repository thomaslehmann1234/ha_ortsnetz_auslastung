"""Authenticated location enrollment preserves existing points and offline reports."""

from datetime import timedelta
from unittest.mock import patch

import pytest

from custom_components.ortsnetz_auslastung import _send
from tests.test_emergency_power import ENTITY, URL, entry

BOUND_URL = f"{URL}/bound"
BINDING_URL = f"{URL}/binding"
EXACT = {"latitude": 52.52021, "longitude": 13.40490}
BOUND = {"public_id": "existing-point", "latitude": 52.52, "longitude": 13.405}
TOKEN = "existing-point.test-secret"
TOKEN_KEY = "measurement_write_token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _entry(hass, *, backup=False, token=TOKEN):
    config = entry(hass, configured=backup)
    hass.config_entries.async_update_entry(config, options={**EXACT, TOKEN_KEY: token})
    return config


async def _start(hass, config):
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _assert_upload(call, expected_url, fields, headers=None):
    assert str(call[1]) == expected_url
    assert {key: call[2][key] for key in fields} == fields
    assert call[3] == headers


async def test_existing_entry_enrolls_and_persists_binding(hass, aioclient_mock):
    config = _entry(hass)
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    await _send(hass, config)
    enrollment, live, next_live = aioclient_mock.mock_calls
    _assert_upload(enrollment, BINDING_URL, EXACT, AUTH)
    assert enrollment[2] == EXACT
    _assert_upload(live, BOUND_URL, BOUND, AUTH)
    _assert_upload(next_live, BOUND_URL, BOUND, AUTH)
    assert config.options == {**EXACT, TOKEN_KEY: TOKEN}

    assert await hass.config_entries.async_unload(config.entry_id)
    aioclient_mock.clear_requests()
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    [first_after_reload] = aioclient_mock.mock_calls
    _assert_upload(first_after_reload, BOUND_URL, BOUND, AUTH)


async def test_rotated_token_reenrolls_the_same_point(hass, aioclient_mock):
    config = _entry(hass)
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    assert await hass.config_entries.async_unload(config.entry_id)
    new_token = "existing-point.new-secret"
    hass.config_entries.async_update_entry(config, options={**EXACT, TOKEN_KEY: new_token})

    aioclient_mock.clear_requests()
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    enrollment, live = aioclient_mock.mock_calls
    new_auth = {"Authorization": f"Bearer {new_token}"}
    _assert_upload(enrollment, BINDING_URL, EXACT, new_auth)
    _assert_upload(live, BOUND_URL, BOUND, new_auth)


async def test_old_client_settings_keep_using_the_legacy_endpoint(hass, aioclient_mock):
    config = _entry(hass, token=None)
    aioclient_mock.post(URL, status=202, json={"accepted": True})
    await _start(hass, config)
    await _send(hass, config)
    assert aioclient_mock.call_count == 2
    for call in aioclient_mock.mock_calls:
        _assert_upload(call, URL, EXACT)
        assert "public_id" not in call[2]


@pytest.mark.parametrize(("status", "reply"), [
    (404, {}),  # An older server has no binding endpoint.
    (401, {}),
    (200, {**BOUND, "public_id": "wrong-point"}),
    (200, {**BOUND, "latitude": 91}),
])
async def test_invalid_or_unavailable_binding_never_falls_back_to_legacy(hass, aioclient_mock, status, reply):
    config = _entry(hass)
    aioclient_mock.post(BINDING_URL, status=status, json=reply)
    await _start(hass, config)
    [enrollment] = aioclient_mock.mock_calls
    _assert_upload(enrollment, BINDING_URL, EXACT, AUTH)


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_bound_endpoint_rejection_does_not_fall_back_to_coordinate_lookup(hass, aioclient_mock, status):
    config = _entry(hass)
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=status)
    await _start(hass, config)
    enrollment, bound = aioclient_mock.mock_calls
    _assert_upload(enrollment, BINDING_URL, EXACT, AUTH)
    _assert_upload(bound, BOUND_URL, BOUND, AUTH)


async def test_changing_configured_location_requests_a_new_binding(hass, aioclient_mock):
    config = _entry(hass)
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    assert await hass.config_entries.async_unload(config.entry_id)
    new_location = {**EXACT, "latitude": 50.1234}
    hass.config_entries.async_update_entry(config, options={**new_location, TOKEN_KEY: TOKEN})

    aioclient_mock.clear_requests()
    aioclient_mock.post(BINDING_URL, status=422)
    await _start(hass, config)
    [enrollment] = aioclient_mock.mock_calls
    _assert_upload(enrollment, BINDING_URL, new_location, AUTH)


async def test_options_require_a_new_token_if_the_server_changes(hass):
    config = _entry(hass)
    form = await hass.config_entries.options.async_init(config.entry_id)
    key = next(key for key in form["data_schema"].schema if key == TOKEN_KEY)
    assert form["data_schema"].schema[key].config["type"] == "password"
    result = await hass.config_entries.options.async_configure(form["flow_id"], {
        "api_url": "https://different.example/v1/measurements",
        "phase_voltages": {"l1_entity": "sensor.l1"}, TOKEN_KEY: TOKEN,
    })
    assert result["errors"] == {TOKEN_KEY: "measurement_write_token_host_changed"}
    assert config.options[TOKEN_KEY] == TOKEN


async def test_queued_backup_transition_is_authenticated_on_replay(hass, aioclient_mock, freezer):
    config = _entry(hass, backup=True)
    hass.states.async_set(ENTITY, "off")
    aioclient_mock.post(BINDING_URL, json=BOUND)
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    await _start(hass, config)
    aioclient_mock.clear_requests()
    aioclient_mock.post(BOUND_URL, status=503)
    freezer.tick(timedelta(minutes=1))
    with patch("custom_components.ortsnetz_auslastung.asyncio.sleep"):
        hass.states.async_set(ENTITY, "on")
        await hass.async_block_till_done(wait_background_tasks=True)
    observed_at = aioclient_mock.mock_calls[0][2]["observed_at"]

    aioclient_mock.clear_requests()
    aioclient_mock.post(BOUND_URL, status=202, json={"accepted": True})
    freezer.tick(timedelta(minutes=5))
    await _send(hass, config)
    current, historical = aioclient_mock.mock_calls
    _assert_upload(current, BOUND_URL, BOUND, AUTH)
    _assert_upload(historical, BOUND_URL, {
        **BOUND, "observed_at": observed_at, "l1_v": -1, "emergency_power_active": True,
    }, AUTH)
    assert config.runtime_data["emergency_queue"].events == []
