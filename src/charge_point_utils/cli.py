"""cpfree: find ChargePoint stations where every port is free."""

import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from enum import IntEnum
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import cyclopts
from cyclopts import Parameter, validators
from loguru import logger
from pydantic import BaseModel, ConfigDict

from charge_point_utils.chargepoint_provider import open_chargepoint_provider
from charge_point_utils.checker import check_location, resolve_stations, watch_location
from charge_point_utils.config import (
    MIN_POLL_INTERVAL_MINUTES,
    AppConfig,
    load_config,
    load_credentials,
    load_server_settings,
)
from charge_point_utils.errors import AuthError, ConfigError, CpFreeError, redact_secrets
from charge_point_utils.mock_provider import MockProvider
from charge_point_utils.notify import DefaultNotifier
from charge_point_utils.output import (
    emit,
    format_compact_report,
    format_discovery,
    format_location_report,
    setup_logging,
)
from charge_point_utils.provider import StationProvider
from charge_point_utils.server import StatusService, create_app, run_server
from charge_point_utils.session_cache import default_cache_path


class ExitCode(IntEnum):
    """Documented under "Exit codes" in the README."""

    FREE = 0  # Also plain success for commands other than `status`.
    NONE_FREE = 1
    CONFIG_ERROR = 2
    AUTH_ERROR = 3
    API_ERROR = 4
    INTERRUPTED = 130


@Parameter(name="*")
class CommonOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: Path | None = None
    """Config file. Default: $CPFREE_CONFIG, ./config.toml, then ~/.config/cpfree/config.toml."""
    mock: bool = False
    """Use built-in fixture data instead of the ChargePoint API (no login needed)."""
    verbose: Annotated[bool, Parameter(alias="-v")] = False
    """Show debug logs."""


_DEFAULT_OPTIONS = CommonOptions()

app = cyclopts.App(
    name="cpfree",
    help="Find ChargePoint stations where every port is free, so you don't share power.",
    version=version("charge-point-utils"),
)


@asynccontextmanager
async def open_provider(*, mock: bool) -> AsyncGenerator[StationProvider]:
    if mock:
        logger.info("Using mock data (--mock)")
        yield MockProvider.builtin()
        return
    credentials = load_credentials()
    async with open_chargepoint_provider(credentials, default_cache_path()) as provider:
        yield provider


def _load_config(options: CommonOptions) -> AppConfig:
    setup_logging(verbose=options.verbose)
    config, path = load_config(options.config)
    logger.debug("Using config {}", path)
    return config


def _exit_code_for(error: CpFreeError) -> ExitCode:
    logger.error("{}", redact_secrets(str(error)))
    match error:
        case ConfigError():
            return ExitCode.CONFIG_ERROR
        case AuthError():
            return ExitCode.AUTH_ERROR
        case _:
            return ExitCode.API_ERROR


@app.command
async def discover(
    location: str | None = None,
    /,
    *,
    radius: Annotated[int | None, Parameter(validator=validators.Number(gt=0, lte=5000))] = None,
    options: CommonOptions = _DEFAULT_OPTIONS,
) -> int:
    """List stations near a location, with a config snippet to paste.

    Args:
        location: Location key from the config. Default: default_location.
        radius: Search radius in meters. Default: the location's discovery_radius_m.
    """
    try:
        config = _load_config(options)
        key, place = config.resolve_location(location)
        radius_m = radius or config.settings_for(key).discovery_radius_m
        async with open_provider(mock=options.mock) as provider:
            found = await provider.find_stations_near(place.lat, place.lon, radius_m)
    except CpFreeError as error:
        return _exit_code_for(error)
    emit(f"{place.name} [{key}] around {place.lat}, {place.lon}")
    emit(format_discovery(key, found, radius_m))
    return ExitCode.FREE


@app.command
async def status(
    location: str | None = None,
    /,
    *,
    all_locations: Annotated[bool, Parameter(name="--all", negative=())] = False,
    compact: Annotated[bool, Parameter(negative=())] = False,
    options: CommonOptions = _DEFAULT_OPTIONS,
) -> int:
    """Show which stations are fully free.

    Exit code 0 if at least one station is fully free, 1 if none is.

    Args:
        location: Location key from the config. Default: default_location.
        all_locations: Check every configured location.
        compact: Short summary that fits a phone screen (e.g. for an iOS Shortcut).
    """
    try:
        config = _load_config(options)
        if all_locations and location is not None:
            raise ConfigError("Pass either a location or --all, not both.")
        if all_locations:
            keys = list(config.locations)
        else:
            keys = [config.resolve_location(location)[0]]
        any_free = False
        async with open_provider(mock=options.mock) as provider:
            for index, key in enumerate(keys):
                place = config.locations[key]
                radius_m = config.settings_for(key).discovery_radius_m
                stations, discovered = await resolve_stations(place, provider, radius_m)
                report = await check_location(key, place, stations, provider, discovered=discovered)
                text = format_compact_report(report) if compact else format_location_report(report)
                emit(("\n" if index else "") + text)
                any_free = any_free or bool(report.fully_free)
    except CpFreeError as error:
        return _exit_code_for(error)
    return ExitCode.FREE if any_free else ExitCode.NONE_FREE


@app.command
async def watch(
    location: str | None = None,
    /,
    *,
    interval: int | None = None,
    options: CommonOptions = _DEFAULT_OPTIONS,
) -> int:
    """Poll a location and notify when a station becomes fully free. Stop with Ctrl-C.

    Args:
        location: Location key from the config. Default: default_location.
        interval: Minutes between checks (at least 2). Default: poll_interval_minutes.
    """
    try:
        config = _load_config(options)
        key, place = config.resolve_location(location)
        settings = config.settings_for(key)
        minutes = interval if interval is not None else settings.poll_interval_minutes
        if minutes < MIN_POLL_INTERVAL_MINUTES:
            msg = f"--interval must be at least {MIN_POLL_INTERVAL_MINUTES} minutes, to avoid hammering the API."
            raise ConfigError(msg)
        notifications = config.notifications
        if notifications.ntfy_topic is None and notifications.desktop == "never":
            logger.warning('No ntfy_topic and desktop = "never": changes are only logged here.')
        notifier = DefaultNotifier(notifications)
        async with open_provider(mock=options.mock) as provider:
            stations, discovered = await resolve_stations(
                place, provider, settings.discovery_radius_m
            )
            if not stations:
                raise ConfigError(f"No stations to watch at {place.name}.")
            logger.info(
                "Watching {} station(s) at {} every {} min. Ctrl-C to stop.",
                len(stations),
                place.name,
                minutes,
            )
            await watch_location(
                key,
                place,
                stations,
                provider,
                notifier,
                interval_s=minutes * 60,
                on_report=lambda report: emit(format_location_report(report) + "\n"),
                discovered=discovered,
            )
    except CpFreeError as error:
        return _exit_code_for(error)
    return ExitCode.FREE


@app.command
async def login(*, options: CommonOptions = _DEFAULT_OPTIONS) -> int:
    """Check that the ChargePoint login works and extend the saved session.

    A session from a browser login expires after 2 hours. This asks ChargePoint's mobile API to
    extend it, as the phone app does (3 small requests, no station checks). Run it regularly,
    e.g. daily from cron.
    """
    setup_logging(verbose=options.verbose)
    try:
        async with open_provider(mock=options.mock) as provider:
            await provider.keep_alive()
    except CpFreeError as error:
        return _exit_code_for(error)
    logger.info("ChargePoint login OK")
    return ExitCode.FREE


@app.command
async def serve(
    *,
    host: str = "127.0.0.1",
    port: Annotated[int, Parameter(validator=validators.Number(gt=0, lt=65536))] = 8787,
    cache_seconds: Annotated[int, Parameter(validator=validators.Number(gte=30))] = 60,
    options: CommonOptions = _DEFAULT_OPTIONS,
) -> int:
    """Serve `status --compact` over HTTP, for an iPhone Shortcut behind Tailscale Funnel.

    Requests need `Authorization: Bearer <CPFREE_API_SECRET>`. Routes: GET /status (default
    location) and GET /status/<location>. Each location is checked at most once per
    cache_seconds, however many requests arrive.

    Args:
        host: Address to listen on. Keep 127.0.0.1 and let Funnel forward to it.
        port: Port to listen on.
        cache_seconds: How long a result is reused (at least 30).
    """
    try:
        config = _load_config(options)
        secret = load_server_settings().api_secret.get_secret_value()
    except CpFreeError as error:
        return _exit_code_for(error)
    service = StatusService(
        config, lambda: open_provider(mock=options.mock), cache_seconds=cache_seconds
    )
    await run_server(create_app(service, secret), host, port)
    return ExitCode.FREE


def main() -> None:
    try:
        app(exit_on_error=False)
    except cyclopts.CycloptsError:
        # cyclopts already printed the usage error.
        sys.exit(ExitCode.CONFIG_ERROR)
    except KeyboardInterrupt:
        logger.info("Stopped.")
        sys.exit(ExitCode.INTERRUPTED)
