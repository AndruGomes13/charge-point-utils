"""`StationProvider` serving fixture data, for trying the CLI and testing without the API."""

from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from charge_point_utils.availability import parse_port_state
from charge_point_utils.errors import StationUnreachableError
from charge_point_utils.geo import distance_m
from charge_point_utils.models import DiscoveredStation, PortState, PortStatus, StationStatus


class MockStation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    lat: float
    lon: float
    address: str | None = None
    snapshots: tuple[tuple[str, ...], ...] = Field(min_length=1)
    """Raw port statuses returned by successive calls; the last one repeats forever."""


class MockFixtures(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stations: dict[int, MockStation]


class MockProvider:
    def __init__(self, fixtures: MockFixtures) -> None:
        self._fixtures = fixtures
        self._calls: dict[int, int] = {}

    @classmethod
    def from_file(cls, path: Path) -> Self:
        return cls(MockFixtures.model_validate_json(path.read_bytes()))

    @classmethod
    def builtin(cls) -> Self:
        resource = files("charge_point_utils").joinpath("fixtures", "mock_stations.json")
        return cls(MockFixtures.model_validate_json(resource.read_text(encoding="utf-8")))

    async def get_station_status(self, device_id: int) -> StationStatus:
        station = self._fixtures.stations.get(device_id)
        if station is None:
            msg = f"Station {device_id}: not in the mock fixtures"
            raise StationUnreachableError(msg)
        call = self._calls.get(device_id, 0)
        self._calls[device_id] = call + 1
        snapshot = station.snapshots[min(call, len(station.snapshots) - 1)]
        ports = tuple(
            PortStatus(
                port_number=number,
                state=parse_port_state(raw) or PortState.UNKNOWN,
                raw_state=raw,
            )
            for number, raw in enumerate(snapshot, start=1)
        )
        return StationStatus(
            device_id=device_id, name=station.name, ports=ports, fetched_at=datetime.now(UTC)
        )

    async def keep_alive(self) -> None:
        pass

    async def find_stations_near(
        self, lat: float, lon: float, radius_m: float
    ) -> list[DiscoveredStation]:
        found: list[DiscoveredStation] = []
        for device_id, station in self._fixtures.stations.items():
            distance = distance_m(lat, lon, station.lat, station.lon)
            if distance <= radius_m:
                found.append(
                    DiscoveredStation(
                        device_id=device_id,
                        name=station.name,
                        address=station.address,
                        latitude=station.lat,
                        longitude=station.lon,
                        port_count=len(station.snapshots[0]),
                        distance_m=distance,
                        network="Mock Network",
                    )
                )
        return sorted(found, key=lambda s: s.distance_m)
