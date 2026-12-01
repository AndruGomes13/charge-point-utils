"""Pure logic turning port statuses into a "can I charge without sharing power?" verdict."""

from collections.abc import Iterable

from charge_point_utils.models import PortState, Verdict

# Raw status strings seen from charging networks, normalized to lower snake case.
# ChargePoint reports "available", "in_use", "unreachable" and "unknown"; the rest are
# defensive aliases so a minor wording change does not turn every port UNKNOWN.
_RAW_STATES: dict[str, PortState] = {
    "available": PortState.AVAILABLE,
    "in_use": PortState.IN_USE,
    "inuse": PortState.IN_USE,
    "charging": PortState.IN_USE,
    "occupied": PortState.IN_USE,
    "busy": PortState.IN_USE,
    "reserved": PortState.IN_USE,
    "unreachable": PortState.UNREACHABLE,
    "offline": PortState.UNREACHABLE,
    "out_of_service": PortState.UNREACHABLE,
    "faulted": PortState.UNREACHABLE,
    "unavailable": PortState.UNREACHABLE,
    "unknown": PortState.UNKNOWN,
}


def parse_port_state(raw: str) -> PortState | None:
    """Map a raw port status string to a `PortState`.

    Returns:
        The state, or None if the string is not a known status (likely an API change).
    """
    normalized = raw.strip().lower().replace(" ", "_").replace("-", "_")
    return _RAW_STATES.get(normalized)


def compute_verdict(states: Iterable[PortState]) -> Verdict:
    """Decide whether a station can be used without sharing power.

    - FULLY_FREE: every port is available, so you get the station's full power.
    - PARTIAL: at least one port is available and at least one is in use (shared power).
    - IN_USE: no port is available and at least one is in use.
    - UNKNOWN: no ports, or no port in use but some port's state is unknown/unreachable,
      so "fully free" cannot be confirmed.
    """
    states = tuple(states)
    if not states:
        return Verdict.UNKNOWN
    if all(s is PortState.AVAILABLE for s in states):
        return Verdict.FULLY_FREE
    any_in_use = any(s is PortState.IN_USE for s in states)
    if any(s is PortState.AVAILABLE for s in states):
        return Verdict.PARTIAL if any_in_use else Verdict.UNKNOWN
    return Verdict.IN_USE if any_in_use else Verdict.UNKNOWN
