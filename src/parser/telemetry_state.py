"""
Telemetry state enumeration for the parser.

Mirrors the `TelemetryState` enum defined in the
`PbTelemetry` package of the telemetry-serializers
`proto/telemetry/status.proto` schema.
"""

from enum import IntEnum


class TelemetryState(IntEnum):
    """Telemetry state values matching PbTelemetry.TelemetryState."""

    INIT = 0
    IDLE = 1
    SETUP_RUN = 2
    RUN = 3
    WAIT_READY = 4
    ERROR = 5
