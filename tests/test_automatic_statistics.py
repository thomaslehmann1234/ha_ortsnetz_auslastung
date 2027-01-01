"""Tests for the pure, bounded-memory automatic statistics collector."""

from custom_components.ortsnetz_auslastung.automatic_statistics import AutomaticStatistics


def test_arithmetic_mean_includes_repeated_reports_and_resets():
    collector = AutomaticStatistics({"l1_entity": "sensor.l1"}, True)
    for value in (230, 240, 240, 220):
        collector.add("l1_v", value)
    assert collector.finish_interval(True) == {
        "l1_v_min": 220, "l1_v_avg": 232.5, "l1_v_max": 240,
    }
    assert collector.finish_interval(True) == {}
    collector.add("l1_v", 225)
    assert collector.finish_interval(True) == {
        "l1_v_min": 225, "l1_v_avg": 225, "l1_v_max": 225,
    }


def test_invalid_values_and_exclusion_markers_do_not_enter_statistics():
    collector = AutomaticStatistics({"l1_entity": "sensor.l1", "grid_frequency_entity": "sensor.hz"}, True)
    for value in (None, float("nan"), float("inf"), -1, 0, 149.9, 300.1):
        collector.add("l1_v", value)
    for value in (None, float("nan"), 44.9, 55.1, -1):
        collector.add("grid_frequency_hz", value)
    assert collector.finish_interval(True) == {}


def test_plausible_statistics_bounds_and_rounding_order():
    collector = AutomaticStatistics({"l1_entity": "sensor.l1", "grid_frequency_entity": "sensor.hz"}, True)
    for value in (150, 250, 300):
        collector.add("l1_v", value)
    for _ in range(1000):
        collector.add("grid_frequency_hz", 50.01)
    result = collector.finish_interval(True)
    assert result["l1_v_min"] == 150
    assert result["l1_v_max"] == 300
    assert result["l1_v_avg"] == (150 + 250 + 300) / 3
    assert result["grid_frequency_hz_min"] == result["grid_frequency_hz_avg"] == result["grid_frequency_hz_max"] == 50.01


def test_manual_group_takes_precedence_and_unmeasured_sources_are_ignored():
    collector = AutomaticStatistics({
        "l1_entity": "sensor.l1", "l1_v_max_entity": "sensor.max",
        "l2_entity": "sensor.l2", "l3_entity": "-1",
        "grid_frequency_entity": "sensor.frequency",
    }, True)
    assert collector.sources == {
        "sensor.l2": [("l2_v", "V")],
        "sensor.frequency": [("grid_frequency_hz", "Hz")],
    }


def test_reused_entity_is_tracked_once_with_both_assignments():
    collector = AutomaticStatistics({"l1_entity": "sensor.voltage", "l2_entity": "sensor.voltage"}, True)
    assert collector.sources == {"sensor.voltage": [("l1_v", "V"), ("l2_v", "V")]}


def test_interrupted_or_unknown_grid_interval_is_discarded():
    collector = AutomaticStatistics({"l1_entity": "sensor.l1"}, True)
    collector.add("l1_v", 230)
    collector.invalidate()
    collector.add("l1_v", 250)
    assert collector.finish_interval(True) == {}
    collector.add("l1_v", 231)
    assert collector.finish_interval(False) == {}
    collector.add("l1_v", 232)
    assert collector.finish_interval(True) == {}
    collector.add("l1_v", 233)
    assert collector.finish_interval(True) == {"l1_v_min": 233, "l1_v_avg": 233, "l1_v_max": 233}
