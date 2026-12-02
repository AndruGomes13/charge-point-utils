import asyncio

import pytest

from charge_point_utils.checker import check_location, resolve_stations, watch_location
from charge_point_utils.config import Location, Station
from charge_point_utils.errors import AuthError
from charge_point_utils.mock_provider import MockProvider
from charge_point_utils.models import DiscoveredStation, LocationReport, StationStatus, Verdict

ROBLE = Location(
    name="Roble",
    lat=37.42634,
    lon=-122.17596,
    stations=(
        Station(device_id=900001, name="Free one"),
        Station(device_id=900002),
        Station(device_id=900005),
        Station(device_id=123),  # Not in the fixtures: unreachable.
    ),
)


class RecordingNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def notify(self, title: str, message: str) -> None:
        self.sent.append((title, message))


def test_check_location_verdicts() -> None:
    report = asyncio.run(check_location("roble", ROBLE, ROBLE.stations, MockProvider.builtin()))
    by_id = {s.device_id: s for s in report.stations}
    assert by_id[900001].verdict is Verdict.FULLY_FREE
    assert by_id[900001].display_name == "Free one"  # Config name wins.
    assert by_id[900002].verdict is Verdict.PARTIAL
    assert by_id[900002].display_name == "MOCK ROBLE / LL1-2"  # Falls back to the network name.
    assert by_id[900005].verdict is Verdict.IN_USE
    assert by_id[123].verdict is Verdict.UNKNOWN
    assert by_id[123].error is not None
    assert [s.device_id for s in report.fully_free] == [900001]
    assert [s.device_id for s in report.stations] == [900001, 900002, 900005, 123]  # Config order.


def test_resolve_stations_discovers_when_none_configured() -> None:
    bare = ROBLE.model_copy(update={"stations": ()})
    stations, discovered = asyncio.run(resolve_stations(bare, MockProvider.builtin(), 250))
    assert discovered
    assert {s.device_id for s in stations} == {900001, 900002, 900003, 900004, 900005, 900006}


def test_resolve_stations_prefers_config() -> None:
    stations, discovered = asyncio.run(resolve_stations(ROBLE, MockProvider.builtin(), 250))
    assert not discovered
    assert stations == ROBLE.stations


def test_watch_notifies_when_station_becomes_fully_free() -> None:
    # Fixture 900003 goes: in use, in use / available (partial), then fully free.
    location = ROBLE.model_copy(update={"stations": (Station(device_id=900003, name="LL1-3"),)})
    notifier = RecordingNotifier()
    reports: list[LocationReport] = []
    asyncio.run(
        watch_location(
            "roble",
            location,
            location.stations,
            MockProvider.builtin(),
            notifier,
            interval_s=0,
            on_report=reports.append,
            max_polls=5,
        )
    )
    assert [r.stations[0].verdict for r in reports] == [
        Verdict.IN_USE,
        Verdict.PARTIAL,
        Verdict.FULLY_FREE,
        Verdict.FULLY_FREE,
        Verdict.FULLY_FREE,
    ]
    assert len(notifier.sent) == 1  # Only on the transition, not on every poll.
    title, message = notifier.sent[0]
    assert "Roble" in title
    assert "LL1-3" in message


def test_watch_announces_already_free_stations_once() -> None:
    notifier = RecordingNotifier()
    asyncio.run(
        watch_location(
            "roble",
            ROBLE,
            ROBLE.stations,
            MockProvider.builtin(),
            notifier,
            interval_s=0,
            on_report=lambda _: None,
            max_polls=3,
        )
    )
    assert len(notifier.sent) == 1
    assert "Free one" in notifier.sent[0][1]


class RejectingProvider:
    async def get_station_status(self, device_id: int) -> StationStatus:
        raise AuthError("rejected")

    async def find_stations_near(
        self, lat: float, lon: float, radius_m: float
    ) -> list[DiscoveredStation]:
        return []

    async def keep_alive(self) -> None:
        pass


def test_auth_errors_are_fatal() -> None:
    with pytest.raises(AuthError, match="rejected"):
        asyncio.run(check_location("roble", ROBLE, ROBLE.stations, RejectingProvider()))
