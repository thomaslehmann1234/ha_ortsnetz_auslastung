"""Small, in-memory accumulators for the regular five-minute reports."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .const import (
    CONF_GRID_FREQUENCY_ENTITY,
    CONF_L1_ENTITY,
    CONF_L2_ENTITY,
    CONF_L3_ENTITY,
    MAX_PHASE_VOLTAGE_V,
    MIN_PHASE_VOLTAGE_V,
)

STATISTIC_SOURCES = {
    "l1_v": (CONF_L1_ENTITY, "V"),
    "l2_v": (CONF_L2_ENTITY, "V"),
    "l3_v": (CONF_L3_ENTITY, "V"),
    "grid_frequency_hz": (CONF_GRID_FREQUENCY_ENTITY, "Hz"),
}
SUFFIXES = ("min", "avg", "max")


@dataclass
class _Samples:
    count: int = 0
    total: float = 0.0
    minimum: float = math.inf
    maximum: float = -math.inf

    def add(self, value: float) -> None:
        self.count += 1
        self.total += value
        self.minimum = min(self.minimum, value)
        self.maximum = max(self.maximum, value)

    def fields(self) -> dict[str, float]:
        if not self.count:
            return {}
        # Clamp rounding error for a constant or nearly constant reading.
        average = min(self.maximum, max(self.minimum, self.total / self.count))
        return {"min": self.minimum, "avg": average, "max": self.maximum}


class AutomaticStatistics:
    """Collect actual HA reports; use bounded memory regardless of update rate."""

    def __init__(self, data: dict, grid_available: bool) -> None:
        self.sources: dict[str, list[tuple[str, str]]] = {}
        for prefix, (key, unit) in STATISTIC_SOURCES.items():
            entity = data.get(key)
            if not isinstance(entity, str) or not entity.startswith("sensor."):
                continue
            # Keep each statistic triplet from one source and interval. A manual
            # assignment (even if temporarily unavailable) owns the whole group.
            if any(data.get(f"{prefix}_{suffix}_entity") for suffix in SUFFIXES):
                continue
            self.sources.setdefault(entity, []).append((prefix, unit))
        self._usable = grid_available
        self._samples: dict[str, _Samples] = {}

    def add(self, prefix: str, value: float | None) -> None:
        """Ignore invalid optional reports, including the -1 exclusion marker."""
        if not self._usable or value is None or not math.isfinite(value):
            return
        if prefix == "grid_frequency_hz":
            valid = 45 <= value <= 55
        else:
            valid = MIN_PHASE_VOLTAGE_V <= value <= MAX_PHASE_VOLTAGE_V
        if valid:
            self._samples.setdefault(prefix, _Samples()).add(value)

    def invalidate(self) -> None:
        """Do not publish an interval which may include island operation."""
        self._usable = False
        self._samples.clear()

    def finish_interval(self, grid_available: bool) -> dict[str, float]:
        """Snapshot once per regular report, then start a fresh interval."""
        fields = {}
        if self._usable and grid_available:
            for prefix, samples in self._samples.items():
                fields.update({f"{prefix}_{suffix}": value for suffix, value in samples.fields().items()})
        self._samples.clear()
        self._usable = grid_available
        return fields
