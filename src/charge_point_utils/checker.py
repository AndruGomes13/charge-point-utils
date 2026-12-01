"""Checks the stations of a location through any `StationProvider`."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from loguru import logger

from charge_point_utils.availability import compute_verdict
from charge_point_utils.config import Location, Station
from charge_point_utils.errors import CpFreeError, ProviderError
from charge_point_utils.models import LocationReport, StationReport, Verdict
from charge_point_utils.notify import Notifier
from charge_point_utils.provider import StationProvider

# Requests in flight at once, to stay gentle with an API we use unofficially.
MAX_CONCURRENT_REQUESTS = 4


async def resolve_stations(
    location: Location, provider: StationProvider, radius_m: float
) -> tuple[tuple[Station, ...], bool]:
    """The location's configured stations, or every station discovered nearby if none are.

    Returns:
        The stations, and whether they were discovered rather than configured.
    """
    if location.stations:
        return location.stations, False
    found = await provider.find_stations_near(location.lat, location.lon, radius_m)
    logger.warning(
        "No stations configured for {}: checking all {} found within {} m. "
        "Run `cpfree discover` and paste them into the config to choose which ones count.",
        location.name,
        len(found),
        radius_m,
    )
    return tuple(Station(device_id=s.device_id) for s in found), True


async def check_station(
    station: Station, provider: StationProvider, limit: asyncio.Semaphore
) -> StationReport:
    """Fetch one station. Errors become an UNKNOWN verdict, except auth errors, which propagate."""
    async with limit:
        try:
            status = await provider.get_station_status(station.device_id)
        except ProviderError as exc:
            logger.debug("Station {} failed: {}", station.device_id, exc)
            return StationReport(
                device_id=station.device_id,
                display_name=station.name or f"device {station.device_id}",
                verdict=Verdict.UNKNOWN,
                error=str(exc),
            )
    return StationReport(
        device_id=station.device_id,
        display_name=station.name or status.name or f"device {station.device_id}",
        verdict=compute_verdict(port.state for port in status.ports),
        status=status,
    )


async def check_location(
    key: str,
    location: Location,
    stations: tuple[Station, ...],
    provider: StationProvider,
    *,
    discovered: bool = False,
) -> LocationReport:
    limit = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(check_station(s, provider, limit)) for s in stations]
    except ExceptionGroup as group:
        # Station errors are already reports, so this is fatal (e.g. AuthError): raise it bare
        # so callers can handle it like any other error.
        first = group.exceptions[0]
        if isinstance(first, CpFreeError):
            raise first from None
        raise
    return LocationReport(
        key=key,
        name=location.name,
        checked_at=datetime.now(UTC),
        stations=tuple(task.result() for task in tasks),
        station_source="discovered" if discovered else "config",
    )


def free_notification(report: LocationReport, newly_free: list[StationReport]) -> tuple[str, str]:
    """Title and message announcing stations that just became fully free."""
    count = len(newly_free)
    title = f"{report.name}: {count} charger{'s' if count > 1 else ''} fully free"
    message = "\n".join(f"{s.display_name} (device {s.device_id})" for s in newly_free)
    return title, message


async def watch_location(
    key: str,
    location: Location,
    stations: tuple[Station, ...],
    provider: StationProvider,
    notifier: Notifier,
    *,
    interval_s: float,
    on_report: Callable[[LocationReport], None],
    discovered: bool = False,
    max_polls: int | None = None,
) -> None:
    """Poll the location and notify when a station becomes fully free.

    A station that is already fully free on the first poll is announced too.
    """
    free_before: set[int] = set()
    polls = 0
    while True:
        report = await check_location(key, location, stations, provider, discovered=discovered)
        on_report(report)
        free_now = {s.device_id for s in report.fully_free}
        newly_free = [s for s in report.fully_free if s.device_id not in free_before]
        for gone in free_before - free_now:
            logger.info("Station {} is no longer fully free", gone)
        if newly_free:
            title, message = free_notification(report, newly_free)
            await notifier.notify(title, message)
        free_before = free_now
        polls += 1
        if max_polls is not None and polls >= max_polls:
            return
        await asyncio.sleep(interval_s)
