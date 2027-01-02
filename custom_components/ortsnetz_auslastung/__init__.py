from __future__ import annotations

import asyncio
import logging
import math
from datetime import UTC, datetime, timedelta

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_state_report_event, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.util.unit_conversion import (
    ApparentPowerConverter,
    ElectricCurrentConverter,
    ElectricPotentialConverter,
    EnergyConverter,
    FrequencyConverter,
    PowerConverter,
)
from homeassistant.loader import async_get_integration

from .const import CONF_API_URL, CONF_GRID_FREQUENCY_ENTITY, CONF_L1_ENTITY, CONF_L2_ENTITY, CONF_L3_ENTITY, CONF_LATITUDE, CONF_LONGITUDE, CONF_PLANT_CAPACITY_KWP, CONF_PV_FORECAST_ENTITY, CONF_SMARTMETER_MODEL, DOMAIN, MAX_PHASE_VOLTAGE_V, MIN_PHASE_VOLTAGE_V, PLATFORMS, status_signal, storage_recommendation_signal
from .const import (
    CONF_AUTO_STATISTICS,
    CONF_BATTERY_CAPACITY,
    CONF_MAX_AGE_MINUTES,
    CONF_MEASUREMENT_WRITE_TOKEN,
    CONF_PUBLISH_ENERGY_DATA,
    OPTIONAL_MEASUREMENT_UNITS,
)
from .emergency import emergency_entity, emergency_status
from .emergency_queue import REPLAY_BATCH_SIZE, EmergencyQueue
from .location_binding import LocationBinding
from .automatic_statistics import AutomaticStatistics, STATISTIC_SOURCES, SUFFIXES

_LOGGER = logging.getLogger(__name__)
_UNSET = object()


def _value(hass: HomeAssistant, entity_id: str, unit: str | None = None) -> float | None:
    """Return a finite sensor value in the expected unit, or None if that is not possible."""
    return _state_value(hass.states.get(entity_id), unit)


def _state_value(state: State | None, unit: str | None, *, warn: bool = True) -> float | None:
    """Convert the actual event state without re-reading a newer value."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    state_unit = state.attributes.get("unit_of_measurement")
    # Sensors without a unit are trusted as before.
    if unit is None or state_unit in (None, unit):
        return value
    if unit == "1" and state_unit in ("", "1"):
        return value
    if unit == "1" and state_unit == "%":
        return value / 100
    converter = {
        "kWh": EnergyConverter, "W": PowerConverter, "VA": ApparentPowerConverter,
        "A": ElectricCurrentConverter, "V": ElectricPotentialConverter, "Hz": FrequencyConverter,
    }.get(unit)
    if converter is not None and state_unit in converter.VALID_UNITS:
        converted = converter.convert(value, state_unit, unit)
        return converted if math.isfinite(converted) else None
    if warn:
        _LOGGER.warning("Sensor %s liefert %s, erwartet wird %s", state.entity_id, state_unit, unit)
    return None


def _valid_report(state: State | None, since: datetime, expected_unit: str | None) -> bool:
    """Require a recent numeric report; apply the normal limits to voltage and frequency."""
    if state is None or state.last_reported < since:
        return False
    if expected_unit is None:
        unit = state.attributes.get("unit_of_measurement")
        if unit in ElectricPotentialConverter.VALID_UNITS:
            expected_unit = "V"
        elif unit in FrequencyConverter.VALID_UNITS:
            expected_unit = "Hz"
    value = _state_value(state, expected_unit, warn=False)
    if value is None:
        return False
    if expected_unit == "V":
        return MIN_PHASE_VOLTAGE_V <= value <= MAX_PHASE_VOLTAGE_V
    if expected_unit == "Hz":
        return 45 <= value <= 55
    return True


def _reported_since(
    hass: HomeAssistant, entity_id: str, since: datetime, unit: str, source_units: dict[str, str],
) -> bool:
    """Check a source and valid reports from the same registered measuring device."""
    if _valid_report(hass.states.get(entity_id), since, unit):
        return True
    registry = er.async_get(hass)
    entity = registry.async_get(entity_id)
    if entity is None or not entity.device_id:
        return False
    # Some MQTT sensors suppress identical reports. A valid measurement from
    # the same device and integration entry still shows that the device is reporting.
    return any(
        _valid_report(hass.states.get(other.entity_id), since, source_units.get(other.entity_id))
        for other in er.async_entries_for_device(registry, entity.device_id)
        if other.entity_id != entity_id
        and other.domain == entity.domain
        and other.platform == entity.platform
        and other.config_entry_id == entity.config_entry_id
        and other.entity_category is None
    )


def _has_stale_sources(
    hass: HomeAssistant, entry: ConfigEntry, name: str, entity_ids: list[str],
    max_age: float, measured_at: datetime, unit: str, source_units: dict[str, str],
) -> bool:
    """Flag any stale source and log once per interrupted group."""
    if not entity_ids or not max_age:
        return False
    since = measured_at - timedelta(minutes=max_age)
    stale = [entity_id for entity_id in dict.fromkeys(entity_ids)
             if not _reported_since(hass, entity_id, since, unit, source_units)]
    runtime = getattr(entry, "runtime_data", None)
    logged = runtime["stale"] if runtime is not None else set()
    if stale and name not in logged:
        logged.add(name)
        _LOGGER.warning(
            "Ortsnetz-Auslastung sendet keine %s: Seit mehr als %g Minuten keine neuen Werte von %s; "
            "Gerät prüfen oder das Höchstalter unter Konfigurieren anpassen",
            name, max_age, ", ".join(stale),
        )
    elif not stale and name in logged:
        logged.remove(name)
        _LOGGER.info("Ortsnetz-Auslastung sendet wieder %s", name)
    return bool(stale)


def _add_optional_measurements(hass: HomeAssistant, data: dict, payload: dict) -> None:
    """Read selected existing sensors, omitting invalid optional values only."""
    capacity = data.get(CONF_BATTERY_CAPACITY)
    if CONF_BATTERY_CAPACITY in data and capacity is None:
        payload[CONF_BATTERY_CAPACITY] = None
    elif capacity is not None:
        if isinstance(capacity, (int, float)) and math.isfinite(capacity) and 0 <= capacity <= 150:
            payload[CONF_BATTERY_CAPACITY] = capacity
        else:
            _LOGGER.warning("Batteriekapazität ist ungültig und wird nicht gesendet")
    for field, unit in OPTIONAL_MEASUREMENT_UNITS.items():
        if not (entity_id := data.get(f"{field}_entity")):
            continue
        value = _value(hass, entity_id, unit)
        if value is None:
            valid = False
        elif field == "battery_soc_percent":
            valid = 0 <= value <= 100
        elif field == "grid_power_w":
            valid = True
        elif field == "power_factor":
            valid = 0 <= value <= 1
        elif field == "apparent_power_va":
            valid = value >= 0
        elif field.endswith("_a"):
            valid = value == -1 or value >= 0
        elif field.startswith("grid_frequency_hz_"):
            valid = 45 <= value <= 55
        else:
            valid = value == -1 or 0 < value <= 500
        if valid:
            payload[field] = value
        else:
            _LOGGER.warning("Optionaler Messwert %s fehlt, hat eine falsche Einheit oder ist ungültig und wird nicht gesendet", field)
    for prefix in ("l1_v", "l2_v", "l3_v", "grid_frequency_hz"):
        fields = [f"{prefix}_{suffix}" for suffix in ("min", "avg", "max")]
        values = [payload[field] for field in fields if field in payload and payload[field] != -1]
        if values != sorted(values):
            for field in fields:
                payload.pop(field, None)
            _LOGGER.warning("Statistik %s erfüllt min <= avg <= max nicht und wird nicht gesendet", prefix)
    if payload.get("apparent_power_va") == 0 and "power_factor" in payload:
        payload.pop("power_factor")
        _LOGGER.warning("Leistungsfaktor wird bei Scheinleistung 0 VA nicht gesendet")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Update existing entries to the current integration name."""
    if entry.version < 3:
        data = dict(entry.data)
        data.pop("token", None)
        hass.config_entries.async_update_entry(entry, title="Ortsnetz-Auslastung", data=data, version=3)
    return True


def _publish(hass: HomeAssistant, entry: ConfigEntry, status: dict | None = None, recommendation: str | None = None) -> None:
    """Update both sensors; None marks a value as unavailable."""
    async_dispatcher_send(hass, status_signal(entry.entry_id), status)
    async_dispatcher_send(hass, storage_recommendation_signal(entry.entry_id), recommendation)


async def _send(
    hass: HomeAssistant, entry: ConfigEntry, emergency_state=_UNSET, *,
    measurement=_UNSET, record_transition: bool = False,
) -> None:
    """Serialize uploads and replay only after a current measurement succeeds."""
    if measurement is _UNSET:
        measurement = _prepare_measurement(hass, entry, emergency_state)
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        await _send_measurement(hass, entry, measurement)
        return
    queue = runtime.get("emergency_queue")
    if queue is not None and record_transition and measurement is not None and queue.matches(*measurement):
        # Store before attempting the POST, even if another request holds the send lock.
        await queue.async_add(measurement[1])
    async with runtime["send_lock"]:
        if queue is not None:
            await queue.async_prune_expired()
        accepted = await _send_measurement(hass, entry, measurement, queue=queue)
        if queue is None or accepted is None or not queue.matches(*accepted):
            return
        live_timestamp = accepted[1]["observed_at"]
        await queue.async_acknowledge(live_timestamp)
        older = [event for event in queue.events if event["observed_at"] < live_timestamp]
        for event in older[:REPLAY_BATCH_SIZE]:
            if queue.is_expired(event["observed_at"]):
                await queue.async_acknowledge(event["observed_at"])
                continue
            historical = {
                **event,
                **queue.location,
                "l1_v": -1,
                "l2_v": -1,
                "l3_v": -1,
            }
            if await _send_measurement(hass, entry, (queue.url, historical), historical=True) is None:
                break
            await queue.async_acknowledge(event["observed_at"])


def _measurement_url(data: dict) -> str:
    url = data[CONF_API_URL].rstrip("/")
    if not url.endswith("/v1/measurements"):
        url = f"{url}/v1/measurements"
    return url


def _prepare_measurement(
    hass: HomeAssistant, entry: ConfigEntry, emergency_state=_UNSET, *,
    observed_at: datetime | None = None,
    statistics: dict[str, float] | None = None,
) -> tuple[str, dict] | None:
    """Capture a measurement synchronously before it can queue behind a send."""
    # Options override the initial setup data.
    data = {**entry.data, **entry.options}
    entity_id = emergency_entity(data)
    emergency = None
    if entity_id:
        state = hass.states.get(entity_id)
        value = state.state if state else None
        emergency = emergency_status(data, value)
        if emergency_state is not _UNSET:
            emergency = emergency_state
    values = [
        -1.0 if data.get(key) in (None, "", "-1", -1) else _value(hass, data[key], "V")
        for key in (CONF_L1_ENTITY, CONF_L2_ENTITY, CONF_L3_ENTITY)
    ]
    measured_at = observed_at or datetime.now(UTC)
    max_age = data.get(CONF_MAX_AGE_MINUTES, 0)
    source_units = {
        data[key]: unit for key, unit in reversed(STATISTIC_SOURCES.values())
        if data.get(key) not in (None, "", "-1", -1)
    }
    measured = [
        data[key] for key, value in zip((CONF_L1_ENTITY, CONF_L2_ENTITY, CONF_L3_ENTITY), values)
        if value not in (None, -1)
    ]
    voltages_stale = not emergency and not any(value is None for value in values) and _has_stale_sources(
        hass, entry, "Spannungswerte", measured, max_age, measured_at, "V", source_units,
    )
    if emergency is not None and (emergency or voltages_stale or any(value is None or (value != -1 and not MIN_PHASE_VOLTAGE_V <= value <= MAX_PHASE_VOLTAGE_V) for value in values)):
        # An explicitly mapped signal can be reported even when the smartmeter is off.
        # Never present backup-circuit voltage as public-grid voltage.
        values = [-1.0, -1.0, -1.0]
    if any(value is None for value in values):
        _LOGGER.warning("Spannungssensor für Ortsnetz-Auslastung ist nicht verfügbar")
        return None
    invalid_phases = [
        f"L{index}={value:g} V"
        for index, value in enumerate(values, start=1)
        if value != -1 and not MIN_PHASE_VOLTAGE_V <= value <= MAX_PHASE_VOLTAGE_V
    ]
    if invalid_phases:
        _LOGGER.error(
            "Ortsnetz-Auslastung sendet keine Messung: unplausible Phasenspannung (%s). "
            "Erwartet werden Werte zwischen %g und %g V oder -1 für ausgeschlossene Phasen; Sensor-Auswahl und Einheit prüfen.",
            ", ".join(invalid_phases), MIN_PHASE_VOLTAGE_V, MAX_PHASE_VOLTAGE_V,
        )
        return None
    if emergency is None and voltages_stale:
        return None
    if emergency is None and all(value == -1 for value in values):
        _LOGGER.warning("Ortsnetz-Auslastung sendet keine Messung: Mindestens eine Phase muss gemessen werden")
        return None
    observed = measured_at.replace(microsecond=0)
    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None:
        # The API's idempotency key has second precision. Rapid on/off events
        # must remain distinct instead of silently keeping the first report.
        if runtime["last_observed"] is not None:
            observed = max(observed, runtime["last_observed"] + timedelta(seconds=1))
        runtime["last_observed"] = observed
    payload = {
        "observed_at": observed.isoformat().replace("+00:00", "Z"),
        "latitude": data[CONF_LATITUDE], "longitude": data[CONF_LONGITUDE],
        "l1_v": values[0], "l2_v": values[1], "l3_v": values[2],
    }
    if entity_id:
        payload["emergency_power_active"] = emergency
    if CONF_PUBLISH_ENERGY_DATA in data:
        payload[CONF_PUBLISH_ENERGY_DATA] = data[CONF_PUBLISH_ENERGY_DATA] is True
    capacity_kwp = data.get(CONF_PLANT_CAPACITY_KWP)
    if CONF_PLANT_CAPACITY_KWP in data:
        payload[CONF_PLANT_CAPACITY_KWP] = capacity_kwp
    smartmeter_model = (data.get(CONF_SMARTMETER_MODEL) or "").strip()
    if CONF_SMARTMETER_MODEL in data:
        payload[CONF_SMARTMETER_MODEL] = smartmeter_model or None

    # Forecast and Frequency
    forecast_kwh = None
    forecast_entity = data.get(CONF_PV_FORECAST_ENTITY)
    if forecast_entity:
        forecast_kwh = _value(hass, forecast_entity, "kWh")
        if forecast_kwh is None:
            _LOGGER.warning("PV-Forecast-Sensor für Ortsnetz-Auslastung ist nicht verfügbar")
        elif not 0 <= forecast_kwh <= 100000:
            _LOGGER.warning("PV-Forecast %g kWh liegt außerhalb von 0 bis 100000 kWh und wird nicht gesendet", forecast_kwh)
        elif capacity_kwp is None:
            _LOGGER.warning("PV-Forecast wird nicht gesendet: Anlagengröße (kWp) fehlt; Spannungswerte werden weiterhin übertragen")
        elif forecast_kwh / capacity_kwp > 10:
            _LOGGER.warning("PV-Forecast %g kWh überschreitet 10 kWh/kWp pro Tag bei %g kWp und wird nicht gesendet", forecast_kwh, capacity_kwp)
        else:
            payload["pv_forecast_kwh"] = forecast_kwh

    frequency_hz = None
    frequency_stale = False
    frequency_entity = data.get(CONF_GRID_FREQUENCY_ENTITY)
    if frequency_entity:
        frequency_hz = _value(hass, frequency_entity, "Hz")
        if frequency_hz is None:
            _LOGGER.warning("Netzfrequenz-Sensor für Ortsnetz-Auslastung ist nicht verfügbar")
        elif not 45 <= frequency_hz <= 55:
            _LOGGER.warning("Netzfrequenz %g Hz liegt außerhalb von 45 bis 55 Hz und wird nicht gesendet", frequency_hz)
        else:
            frequency_stale = _has_stale_sources(
                hass, entry, "Netzfrequenz", [frequency_entity], max_age, measured_at, "Hz", source_units,
            )
            if not frequency_stale:
                payload["grid_frequency_hz"] = frequency_hz
    _add_optional_measurements(hass, data, payload)
    if frequency_stale:
        for suffix in SUFFIXES:
            payload.pop(f"grid_frequency_hz_{suffix}", None)
    if statistics and data.get(CONF_AUTO_STATISTICS) is True and (not entity_id or emergency is False):
        for prefix in STATISTIC_SOURCES:
            # No statistics for an excluded/unavailable current measurement.
            # A configured manual group always takes precedence.
            if prefix not in payload or payload[prefix] == -1 or any(
                data.get(f"{prefix}_{suffix}_entity") for suffix in SUFFIXES
            ):
                continue
            for suffix in SUFFIXES:
                field = f"{prefix}_{suffix}"
                if field in statistics:
                    payload[field] = statistics[field]
    if all(value == -1 for value in values):
        # A status-only report must not contain island-grid electrical values.
        for field in ("grid_frequency_hz", "grid_power_w", *OPTIONAL_MEASUREMENT_UNITS):
            if field not in ("battery_soc_percent",):
                payload.pop(field, None)
    return _measurement_url(data), payload


async def _send_measurement(
    hass: HomeAssistant, entry: ConfigEntry, measurement: tuple[str, dict] | None, *,
    queue: EmergencyQueue | None = None, historical: bool = False,
) -> tuple[str, dict] | None:
    if measurement is None:
        _publish(hass, entry)
        return None
    url, payload = measurement
    # Entries saved before the HTTPS check may still contain an http:// address.
    if not url.lower().startswith("https://"):
        _LOGGER.error("Ortsnetz-Auslastung sendet keine Messung: Die API-Adresse muss mit https:// beginnen; bitte unter Konfigurieren korrigieren")
        return None

    runtime = getattr(entry, "runtime_data", None)
    binding = runtime.get("location_binding") if runtime is not None else None
    version = None if historical else str((await async_get_integration(hass, DOMAIN)).version)
    session = async_get_clientsession(hass)
    for attempt in range(1 if historical else 2):
        if queue is not None and queue.events and queue.matches(url, payload):
            data = {**entry.data, **entry.options}
            entity_id = emergency_entity(data)
            state = hass.states.get(entity_id) if entity_id else None
            current = emergency_status(data, state.state if state else None)
            if current is not payload["emergency_power_active"] or (
                queue.events[-1]["observed_at"] > payload["observed_at"]
            ):
                # A switch may have happened while waiting for the lock or the short retry.
                measurement = _prepare_measurement(hass, entry)
                if measurement is None:
                    _publish(hass, entry)
                    return None
                if not queue.matches(*measurement):
                    # An options update is about to reload this entry.
                    return None
                url, payload = measurement
        if version is not None:
            payload["integration_version"] = version
        values = (payload["l1_v"], payload["l2_v"], payload["l3_v"])
        try:
            upload_url, upload_data = url, payload
            headers = None
            if binding is not None:
                upload = await binding.async_prepare_upload(session, url, payload)
                if upload is None:
                    break
                upload_url, upload_data = upload
                headers = binding.headers
            async with session.post(
                upload_url, json=upload_data, headers=headers, timeout=10, allow_redirects=False,
            ) as response:
                if response.status < 300:
                    if historical:
                        return url, payload
                    try:
                        result = await response.json(content_type=None)
                    except ValueError:
                        _LOGGER.warning("Ortsnetz-API lieferte kein gültiges JSON")
                        result = None
                    if not isinstance(result, dict):
                        result = {}
                    # Tuples instead of sets: unexpected lists or dicts must not raise TypeError.
                    status = result.get("status")
                    if not (
                        isinstance(status, dict)
                        and status.get("overall") in ("green", "yellow", "red")
                        and all(
                            status.get(key) in (("unavailable",) if value == -1 else ("green", "yellow", "red"))
                            for key, value in zip(("l1", "l2", "l3"), values)
                        )
                    ):
                        _LOGGER.debug("Ortsnetz-API lieferte noch keinen Spannungsstatus")
                        status = None
                    recommendation = result.get("storage_recommendation")
                    if recommendation not in ("charge", "discharge", "none"):
                        recommendation = None
                    _publish(hass, entry, status, recommendation)
                    return url, payload
                if response.status == 404 and upload_url != url:
                    _LOGGER.error("Ortsnetz-Auslastung: Der gespeicherte Messpunkt ist am Server nicht verfügbar")
                    if not historical:
                        _publish(hass, entry)
                    return None
                if response.status in (401, 403, 422):
                    if response.status == 401:
                        _LOGGER.error("Ortsnetz-Auslastung: Schreib-Token für diesen Messpunkt ungültig")
                    elif response.status == 403:
                        _LOGGER.error(
                            "Ortsnetz-API: Standort gesperrt (HTTP 403) oder Schreib-Token erforderlich"
                        )
                    else:
                        _LOGGER.error(
                            "Ortsnetz-API hat die Messung abgelehnt (HTTP 422); Sensorwerte und Konfiguration prüfen"
                        )
                    if not historical:
                        _publish(hass, entry)
                    return None
                _LOGGER.warning("Ortsnetz-API antwortete mit HTTP %s", response.status)
        except (asyncio.TimeoutError, aiohttp.ClientError, OSError) as error:
            _LOGGER.warning("Ortsnetz-Messung konnte nicht gesendet werden: %s", error)
        if attempt == 0 and not historical:
            await asyncio.sleep(5)
    if not historical:
        _publish(hass, entry)
    return None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = {**entry.data, **entry.options}
    backup_entity = emergency_entity(data)
    url = _measurement_url(data)
    location = data[CONF_LATITUDE], data[CONF_LONGITUDE]
    binding = None
    if token := data.get(CONF_MEASUREMENT_WRITE_TOKEN):
        binding = LocationBinding(hass, entry.entry_id, url, *location, token)
        await binding.async_load()
    queue = None
    last_observed = None
    if backup_entity:
        queue = EmergencyQueue(hass, entry.entry_id, url, *location)
        last_observed = await queue.async_load()
    entry.runtime_data = {
        "send_lock": asyncio.Lock(), "last_observed": last_observed, "stale": set(), "emergency_queue": queue,
        "location_binding": binding,
    }
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    collector: AutomaticStatistics | None = None

    def grid_available() -> bool:
        if not backup_entity:
            return True
        state = hass.states.get(backup_entity)
        return emergency_status(data, state.state if state else None) is False

    @callback
    def start_send(now: datetime | None = None) -> None:
        """Run each send as an entry task so unloading cancels it, including the retry wait."""
        # Only the regular timer closes a completed interval. Take the snapshot
        # and prepare the matching measurement before queueing the send.
        statistics = collector.finish_interval(grid_available()) if collector is not None and now is not None else None
        measurement = _prepare_measurement(hass, entry, observed_at=now, statistics=statistics)
        entry.async_create_background_task(
            hass, _send(hass, entry, measurement=measurement), f"{DOMAIN}_send_{entry.entry_id}"
        )

    @callback
    def start_sending(_: HomeAssistant) -> None:
        """Wait for HA startup before regular uploads and backup-power events."""
        nonlocal collector
        if data.get(CONF_AUTO_STATISTICS) is True:
            collector = AutomaticStatistics(data, grid_available())
            if collector.sources:
                @callback
                def collect(event) -> None:
                    if not grid_available():
                        collector.invalidate()
                        return
                    for prefix, unit in collector.sources[event.data["entity_id"]]:
                        collector.add(prefix, _state_value(event.data.get("new_state"), unit, warn=False))

                # HA emits one OR the other event per write. Including unchanged
                # reports gives an arithmetic mean of actual sensor readings.
                entry.async_on_unload(async_track_state_change_event(hass, collector.sources, collect))
                entry.async_on_unload(async_track_state_report_event(hass, collector.sources, collect))
        entry.async_on_unload(async_track_time_interval(hass, start_send, timedelta(minutes=5)))
        if backup_entity:
            @callback
            def emergency_changed(event) -> None:
                old, new = event.data.get("old_state"), event.data.get("new_state")
                if old is not None and new is not None and old.state == new.state:
                    return
                previous = emergency_status(data, old.state if old else None)
                value = emergency_status(data, new.state if new else None)
                if collector is not None and (value is not False or previous is not False):
                    collector.invalidate()
                measurement = _prepare_measurement(hass, entry, value, observed_at=event.time_fired)
                entry.async_create_background_task(
                    hass,
                    _send(hass, entry, measurement=measurement, record_transition=value is not None and value is not previous),
                    f"{DOMAIN}_emergency_{entry.entry_id}",
                )

            entry.async_on_unload(async_track_state_change_event(hass, [backup_entity], emergency_changed))
        start_send()

    entry.async_on_unload(async_at_started(hass, start_sending))
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete local measurement point state when the integration is removed."""
    await EmergencyQueue.storage(hass, entry.entry_id).async_remove()
    await LocationBinding.storage(hass, entry.entry_id).async_remove()
