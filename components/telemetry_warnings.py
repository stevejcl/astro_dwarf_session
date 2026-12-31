"""Shared telemetry warning thresholds."""

LOW_BATTERY_PCT = 15
LOW_DISK_GB = 15


def is_low_battery(value) -> bool:
    return value is not None and value < LOW_BATTERY_PCT


def is_low_storage(value) -> bool:
    return value is not None and value < LOW_DISK_GB
