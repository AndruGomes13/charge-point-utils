import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from charge_point_utils.config import load_server_settings, parse_config
from charge_point_utils.errors import AuthError, ConfigError
from charge_point_utils.mock_provider import MockProvider
from charge_point_utils.models import DiscoveredStation, StationStatus
from charge_point_utils.provider import StationProvider
from charge_point_utils.server import StatusService, create_app

Client = TestClient[web.Request, web.Application]
SECRET = "s" * 40
AUTH = {"Authorization": f"Bearer {SECRET}"}
CONFIG = parse_config("""
default_location = "roble"

[locations.roble]
name = "Roble"
lat = 37.42634
lon = -122.17596

[[locations.roble.stations]]
device_id = 900001
name = "LL1-1"

[[locations.roble.stations]]
device_id = 900002
name = "LL1-2"
""")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class CountingFactory:
    """Opens a provider and counts how often, i.e. how often ChargePoint would be queried."""

    def __init__(self, make: Callable[[], StationProvider]) -> None:
        self.make = make
        self.opened = 0

    @asynccontextmanager
    async def __call__(self) -> AsyncGenerator[StationProvider]:
        self.opened += 1
        await asyncio.sleep(0.01)  # Let concurrent requests pile up.
        yield self.make()


class ExpiredLogin:
    async def get_station_status(self, device_id: int) -> StationStatus:
        raise AuthError("CP_COULOMB_TOKEN was rejected (expired?)")

    async def find_stations_near(
        self, lat: float, lon: float, radius_m: float
    ) -> list[DiscoveredStation]:
        return []

    async def keep_alive(self) -> None:
        pass


def serve(
    factory: CountingFactory,
    test: Callable[[Client, Clock], Awaitable[None]],
) -> None:
    async def main() -> None:
        clock = Clock()
        service = StatusService(CONFIG, factory, cache_seconds=60, clock=clock)
        async with TestClient(TestServer(create_app(service, SECRET))) as client:
            await test(client, clock)

    asyncio.run(main())


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": SECRET}, {"X-Secret": SECRET}],
)
def test_requests_without_the_secret_are_rejected(headers: dict[str, str]) -> None:
    factory = CountingFactory(MockProvider.builtin)

    async def test(client: Client, clock: Clock) -> None:
        response = await client.get("/status", headers=headers)
        assert response.status == 401
        assert await response.text() == "Unauthorized"

    serve(factory, test)
    assert factory.opened == 0  # Never reaches ChargePoint.


def test_status_returns_compact_text() -> None:
    async def test(client: Client, clock: Clock) -> None:
        response = await client.get("/status", headers=AUTH)
        assert response.status == 200
        assert response.content_type == "text/plain"
        text = await response.text()
        assert text.startswith("Roble · ")
        assert "✅ Free (1):\nLL1-1\n" in text
        assert "🟡 One port open (1):\nLL1-2\n" in text

    serve(CountingFactory(MockProvider.builtin), test)


def test_results_are_cached_per_location() -> None:
    factory = CountingFactory(MockProvider.builtin)

    async def test(client: Client, clock: Clock) -> None:
        for _ in range(3):
            assert (await client.get("/status/roble", headers=AUTH)).status == 200
        assert factory.opened == 1
        clock.now = 61
        await client.get("/status", headers=AUTH)
        assert factory.opened == 2

    serve(factory, test)


def test_concurrent_requests_share_one_check() -> None:
    factory = CountingFactory(MockProvider.builtin)

    async def test(client: Client, clock: Clock) -> None:
        responses = await asyncio.gather(*(client.get("/status", headers=AUTH) for _ in range(5)))
        assert [r.status for r in responses] == [200] * 5

    serve(factory, test)
    assert factory.opened == 1


def test_unknown_location() -> None:
    async def test(client: Client, clock: Clock) -> None:
        response = await client.get("/status/mars", headers=AUTH)
        assert response.status == 404
        assert "Unknown location 'mars'" in await response.text()

    serve(CountingFactory(MockProvider.builtin), test)


def test_login_problem_is_reported_and_cached() -> None:
    factory = CountingFactory(ExpiredLogin)

    async def test(client: Client, clock: Clock) -> None:
        for _ in range(2):
            response = await client.get("/status", headers=AUTH)
            assert response.status == 503
            assert "expired" in await response.text()

    serve(factory, test)
    assert factory.opened == 1  # A failure is not retried in a burst.


def test_server_secret_is_required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # No stray .env file.
    monkeypatch.delenv("CPFREE_API_SECRET", raising=False)
    with pytest.raises(ConfigError, match="CPFREE_API_SECRET"):
        load_server_settings()
    monkeypatch.setenv("CPFREE_API_SECRET", "too-short")
    with pytest.raises(ConfigError, match="at least 32"):
        load_server_settings()
    monkeypatch.setenv("CPFREE_API_SECRET", SECRET)
    assert load_server_settings().api_secret.get_secret_value() == SECRET


class LeakyLogin(ExpiredLogin):
    async def get_station_status(self, device_id: int) -> StationStatus:
        raise AuthError("rejected coulomb_sess=0123456789abcdef0123456789abcdef%23Dfeedbeef")


def test_error_replies_never_contain_a_token() -> None:
    async def test(client: Client, clock: Clock) -> None:
        response = await client.get("/status", headers=AUTH)
        text = await response.text()
        assert response.status == 503
        assert "0123456789abcdef" not in text
        assert "coulomb_sess=[redacted]" in text

    serve(CountingFactory(LeakyLogin), test)
