"""HTTP endpoint serving `status --compact`, for an iPhone Shortcut behind Tailscale Funnel.

Funnel makes the endpoint public, so every request needs the shared secret, and results are
cached so that no amount of traffic can make the account hit ChargePoint more than once per
`cache_seconds` per location.
"""

import asyncio
import hmac
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from aiohttp import web
from aiohttp.typedefs import Handler
from loguru import logger

from charge_point_utils.checker import check_location, resolve_stations
from charge_point_utils.config import AppConfig
from charge_point_utils.errors import AuthError, CpFreeError, UnknownLocationError, redact_secrets
from charge_point_utils.output import format_compact_report
from charge_point_utils.provider import StationProvider

ProviderFactory = Callable[[], AbstractAsyncContextManager[StationProvider]]

_TEXT = "text/plain"


class StatusService:
    """Compact status per location, fetched at most once per `cache_seconds`."""

    def __init__(
        self,
        config: AppConfig,
        open_provider: ProviderFactory,
        *,
        cache_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._open_provider = open_provider
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, int, str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def compact_status(self, location: str | None) -> tuple[int, str]:
        """HTTP status code and body. Errors are cached too, so failures are not retried in bursts."""
        key, place = self._config.resolve_location(location)
        async with self._locks.setdefault(key, asyncio.Lock()):
            cached = self._cache.get(key)
            if cached is not None and self._clock() - cached[0] < self._cache_seconds:
                return cached[1], cached[2]
            try:
                async with self._open_provider() as provider:
                    radius_m = self._config.settings_for(key).discovery_radius_m
                    stations, discovered = await resolve_stations(place, provider, radius_m)
                    report = await check_location(
                        key, place, stations, provider, discovered=discovered
                    )
                result = (200, format_compact_report(report))
            except AuthError as error:
                result = (503, f"ChargePoint login problem: {redact_secrets(str(error))}")
            except CpFreeError as error:
                result = (502, f"ChargePoint error: {redact_secrets(str(error))}")
            self._cache[key] = (self._clock(), *result)
            return result


def create_app(service: StatusService, secret: str) -> web.Application:
    expected = f"Bearer {secret}".encode()

    @web.middleware
    async def require_secret(request: web.Request, handler: Handler) -> web.StreamResponse:
        given = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            logger.warning("Rejected unauthenticated request for {}", request.path)
            return web.Response(status=401, text="Unauthorized", content_type=_TEXT)
        return await handler(request)

    async def status(request: web.Request) -> web.Response:
        location = request.match_info.get("location")
        try:
            code, text = await service.compact_status(location)
        except UnknownLocationError as error:
            return web.Response(status=404, text=str(error), content_type=_TEXT)
        logger.info("GET {} -> {}", request.path, code)
        return web.Response(status=code, text=text, content_type=_TEXT)

    app = web.Application(middlewares=[require_secret])
    app.router.add_get("/status", status)
    app.router.add_get("/status/{location}", status)
    return app


async def run_server(app: web.Application, host: str, port: int) -> None:
    """Serve until cancelled (Ctrl-C)."""
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
        logger.info("Serving on http://{}:{}/status (Ctrl-C to stop)", host, port)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
