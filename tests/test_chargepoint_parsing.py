"""Translation of python-chargepoint models into ours, using response shapes from the library's tests."""

import json
from collections.abc import Iterator

import pytest
from loguru import logger
from python_chargepoint.types import MapStation, StationInfo

from charge_point_utils.chargepoint_provider import (
    map_station_to_discovered,
    station_info_to_status,
)
from charge_point_utils.errors import ResponseParseError
from charge_point_utils.models import PortState


def station_json(*port_statuses: str) -> dict[str, object]:
    return {
        "deviceId": 13055991,
        "name": ["STANFORD", "ROBLE LL1-2"],
        "portsInfo": {
            "portCount": len(port_statuses),
            "ports": [
                {"outletNumber": number, "status": status, "statusV2": status}
                for number, status in reversed(list(enumerate(port_statuses, start=1)))
            ],
        },
        "stationStatusV2": "available",
    }


@pytest.fixture
def errors() -> Iterator[list[str]]:
    messages: list[str] = []
    sink = logger.add(messages.append, level="ERROR", format="{message}")
    yield messages
    logger.remove(sink)


def test_station_info_to_status() -> None:
    raw = station_json("in_use", "available")
    status = station_info_to_status(StationInfo.model_validate(raw))
    assert status.device_id == 13055991
    assert status.name == "STANFORD / ROBLE LL1-2"
    assert [p.port_number for p in status.ports] == [1, 2]  # Sorted by outlet.
    assert [p.state for p in status.ports] == [PortState.IN_USE, PortState.AVAILABLE]
    assert status.ports[0].raw_state == "in_use"


def test_unrecognized_status_is_unknown_and_logs_raw_response(errors: list[str]) -> None:
    raw = station_json("available", "plugged_in_maybe")
    body = json.dumps(raw).encode()
    status = station_info_to_status(StationInfo.model_validate(raw), raw=body)
    assert [p.state for p in status.ports] == [PortState.AVAILABLE, PortState.UNKNOWN]
    assert len(errors) == 1
    assert "plugged_in_maybe" in errors[0]
    assert '"deviceId": 13055991' in errors[0]  # The raw body is in the log.


def test_missing_ports_is_parse_error_with_raw_response(errors: list[str]) -> None:
    raw = {"deviceId": 13055991, "name": ["X"], "portsInformation": {"ports": []}}
    body = json.dumps(raw).encode()
    with pytest.raises(ResponseParseError, match="no ports"):
        station_info_to_status(StationInfo.model_validate(raw), raw=body)
    assert "portsInformation" in errors[0]


def test_missing_device_id_is_parse_error(errors: list[str]) -> None:
    raw = {"error": "station not found"}
    with pytest.raises(ResponseParseError, match="no deviceId"):
        station_info_to_status(StationInfo.model_validate(raw), raw=json.dumps(raw).encode())
    assert "station not found" in errors[0]


def test_map_station_to_discovered() -> None:
    station = MapStation.model_validate(
        {
            "device_id": 99991111,
            "lat": 37.4264,
            "lon": -122.1760,
            "name1": "STANFORD",
            "name2": "ROBLE LL1-3",
            "address1": "375 Santa Teresa St",
            "city": "Stanford",
            "network_display_name": "ChargePoint Network",
            "total_port_count": 2,
        }
    )
    found = map_station_to_discovered(station, 37.42634, -122.17596)
    assert found is not None
    assert found.name == "STANFORD / ROBLE LL1-3"
    assert found.address == "375 Santa Teresa St, Stanford"
    assert found.port_count == 2
    assert found.distance_m < 10


def test_home_chargers_are_not_discovered() -> None:
    station = MapStation.model_validate({"device_id": 1, "is_home": True})
    assert map_station_to_discovered(station, 0, 0) is None
