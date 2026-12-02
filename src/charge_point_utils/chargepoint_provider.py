"""`StationProvider` backed by the unofficial `python-chargepoint` library.

This is the only module that imports the library. Its models and exceptions are translated to
ours here, so swapping libraries or adding another network only touches this file.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

import aiohttp
from loguru import logger
from pydantic import SecretStr, ValidationError
from python_chargepoint import ChargePoint
from python_chargepoint.exceptions import (
    CommunicationError,
    DatadomeCaptcha,
    InvalidSession,
    LoginError,
)
from python_chargepoint.global_config import ZoomBounds
from python_chargepoint.types import MapStation, StationInfo

from charge_point_utils.availability import parse_port_state
from charge_point_utils.config import Credentials
from charge_point_utils.errors import (
    AccessBlockedError,
    AuthError,
    CpFreeError,
    ResponseParseError,
    StationUnreachableError,
    describe_network_error,
)
from charge_point_utils.geo import bounding_box, distance_m
from charge_point_utils.models import DiscoveredStation, PortState, PortStatus, StationStatus
from charge_point_utils.session_cache import clear_session, load_session, save_session

_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
_COULOMB_SESSION = "coulomb_sess"
_MAX_LOGGED_BODY_CHARS = 20_000
_DATADOME_HINT = (
    "ChargePoint's bot protection (Datadome) blocked the password login. Log in at "
    "https://driver.chargepoint.com in a browser, copy the `coulomb_sess` cookie and set it as "
    "CP_COULOMB_TOKEN='...' (single quotes: the value contains #). It is cached afterwards."
)
_FIREWALL_HINT = (
    "ChargePoint's firewall (Cloudflare) refused the request with an HTTP 403 block page. This is "
    "not a credentials problem. In 2026-11 the cause was the User-Agent python-chargepoint sends "
    "(https://github.com/mbillow/python-chargepoint/issues/23, worked around by the fork pinned "
    "in pyproject.toml); check that issue for a new block or fix."
)

# Raw body of the last response read by the current asyncio task. The library parses responses
# itself, so this is how we get at the raw JSON to log it when parsing fails.
_last_raw_body: ContextVar[bytes | None] = ContextVar("_last_raw_body", default=None)


class _RecordingResponse(aiohttp.ClientResponse):
    async def read(self) -> bytes:
        body = await super().read()
        _last_raw_body.set(body)
        return body


def _new_http_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        cookie_jar=aiohttp.CookieJar(),
        response_class=_RecordingResponse,
        timeout=_REQUEST_TIMEOUT,
    )


def _join(separator: str, *parts: str | None) -> str:
    return separator.join(p.strip() for p in parts if p is not None and p.strip() != "")


def _classify_forbidden(exc: CommunicationError) -> CpFreeError | None:
    """Recognize bot-protection 403s from the body the library just read (it hides them)."""
    if exc.response.status != 403:
        return None
    body = (_last_raw_body.get() or b"").lower()
    if b"captcha-delivery.com" in body:
        return AuthError(_DATADOME_HINT)
    if b"cloudflare" in body:
        return AccessBlockedError(_FIREWALL_HINT)
    return None


def _parse_failure(context: str, detail: str, raw: bytes | None) -> ResponseParseError:
    """Log the raw response and build the error, so API changes are easy to diagnose."""
    if raw is None:
        logger.error("{}: unexpected response ({}); raw body unavailable", context, detail)
    else:
        text = raw.decode("utf-8", errors="replace")
        if len(text) > _MAX_LOGGED_BODY_CHARS:
            text = text[:_MAX_LOGGED_BODY_CHARS] + f"... [{len(raw)} bytes total]"
        logger.error("{}: unexpected response ({}). Raw response:\n{}", context, detail, text)
    return ResponseParseError(f"{context}: unexpected response from ChargePoint ({detail})")


def station_info_to_status(info: StationInfo, raw: bytes | None = None) -> StationStatus:
    """Translate the library's `StationInfo` into our `StationStatus`.

    The library fills missing fields with defaults instead of failing, so a renamed field shows
    up as a zero device ID, no ports or empty statuses. Those are reported as parse errors.
    """
    context = f"Station {info.device_id or '?'}"
    if info.device_id <= 0:
        raise _parse_failure(context, "no deviceId; is the device ID correct?", raw)
    if not info.ports_info.ports:
        raise _parse_failure(context, "no ports listed", raw)

    ports: list[PortStatus] = []
    unrecognized: list[str] = []
    for port in sorted(info.ports_info.ports, key=lambda p: p.outlet_number):
        raw_state = port.status_v2 or port.status
        state = parse_port_state(raw_state)
        if state is None:
            unrecognized.append(raw_state)
            state = PortState.UNKNOWN
        ports.append(PortStatus(port_number=port.outlet_number, state=state, raw_state=raw_state))
    if unrecognized:
        # Not fatal (the port shows as UNKNOWN), but log the raw response to fix the mapping.
        _parse_failure(context, f"unrecognized port status {unrecognized!r}", raw)

    name = _join(" / ", *info.name) or None
    return StationStatus(
        device_id=info.device_id, name=name, ports=tuple(ports), fetched_at=datetime.now(UTC)
    )


def map_station_to_discovered(
    station: MapStation, lat: float, lon: float
) -> DiscoveredStation | None:
    """Translate a map search result; None for entries that are not public stations."""
    if station.is_home or station.device_id <= 0:
        return None
    name = _join(" / ", station.name1, station.name2)
    address = _join(", ", station.address1, station.city)
    return DiscoveredStation(
        device_id=station.device_id,
        name=name or f"device {station.device_id}",
        address=address or None,
        latitude=station.lat,
        longitude=station.lon,
        port_count=station.total_port_count or len(station.ports),
        distance_m=distance_m(lat, lon, station.lat, station.lon),
        network=station.network_display_name,
    )


class _Authenticator:
    """Logs in with, in order: the cached session, CP_COULOMB_TOKEN, CP_PASSWORD."""

    def __init__(self, credentials: Credentials, cache_path: Path | None) -> None:
        self._credentials = credentials
        self._cache_path = cache_path

    @property
    def username(self) -> str:
        return self._credentials.username

    async def login(self, *, allow_tokens: bool = True) -> ChargePoint:
        """Return a logged-in client. Set `allow_tokens=False` after a token was just rejected."""
        if allow_tokens:
            if self._cache_path is not None:
                cached = load_session(self._cache_path, self.username)
                if cached is not None:
                    client = await self._login_with_token(cached, "cached session")
                    if client is not None:
                        return client
                    clear_session(self._cache_path)
            if self._credentials.coulomb_token is not None:
                client = await self._login_with_token(
                    self._credentials.coulomb_token, "CP_COULOMB_TOKEN"
                )
                if client is not None:
                    self.save(client)
                    return client
        if self._credentials.password is not None:
            client = await self._login_with_password(self._credentials.password)
            self.save(client)
            return client
        if self._credentials.coulomb_token is not None:
            msg = "CP_COULOMB_TOKEN was rejected (expired?). Copy a fresh coulomb_sess cookie, or set CP_PASSWORD."
        else:
            msg = "No usable ChargePoint login: set CP_PASSWORD (or CP_COULOMB_TOKEN)."
        raise AuthError(msg)

    def save(self, client: ChargePoint) -> None:
        token = client.coulomb_token
        if self._cache_path is not None and token is not None and token != "":
            save_session(self._cache_path, self.username, token)

    async def _login_with_token(self, token: SecretStr, source: str) -> ChargePoint | None:
        session = _new_http_session()
        try:
            client = await ChargePoint.create(
                self.username, coulomb_token=token.get_secret_value(), session=session
            )
        except (InvalidSession, LoginError):
            await session.close()
            logger.info("ChargePoint rejected the {} (expired?)", source)
            return None
        except BaseException as exc:
            await session.close()
            if (error := _translate_login_error(exc)) is not None:
                raise error from exc
            raise
        logger.debug("Logged in to ChargePoint with the {}", source)
        return client

    async def _login_with_password(self, password: SecretStr) -> ChargePoint:
        session = _new_http_session()
        try:
            client = await ChargePoint.create(self.username, session=session)
            await client.login_with_password(password.get_secret_value())
        except BaseException as exc:
            await session.close()
            if (error := _translate_login_error(exc)) is not None:
                raise error from exc
            raise
        logger.debug("Logged in to ChargePoint with username and password")
        return client


def _translate_login_error(exc: BaseException) -> CpFreeError | None:
    """Our error for a library/network failure during login; None to re-raise as is."""
    if isinstance(exc, CommunicationError) and (blocked := _classify_forbidden(exc)) is not None:
        return blocked
    match exc:
        case DatadomeCaptcha():
            return AuthError(_DATADOME_HINT)
        case LoginError():
            return AuthError(
                f"ChargePoint rejected the login for CP_USERNAME (HTTP {exc.response.status}). "
                "Check CP_USERNAME and CP_PASSWORD."
            )
        case CommunicationError():
            return AuthError(
                f"ChargePoint login failed: {exc.message} (HTTP {exc.response.status})"
            )
        case aiohttp.ClientError() | TimeoutError():
            return AuthError(f"Cannot reach ChargePoint to log in: {describe_network_error(exc)}")
        case _:
            return None


class ChargePointProvider:
    def __init__(self, authenticator: _Authenticator, client: ChargePoint) -> None:
        self._auth = authenticator
        self._client = client
        self._relogin_lock = asyncio.Lock()
        # Replaced sessions may still have requests in flight; close them on exit.
        self._retired_sessions: list[aiohttp.ClientSession] = []

    async def get_station_status(self, device_id: int) -> StationStatus:
        context = f"Station {device_id}"
        info = await self._call(context, lambda client: client.get_station(device_id))
        return station_info_to_status(info, raw=_last_raw_body.get())

    async def find_stations_near(
        self, lat: float, lon: float, radius_m: float
    ) -> list[DiscoveredStation]:
        box = bounding_box(lat, lon, radius_m)
        bounds = ZoomBounds(
            sw_lat=box.sw_lat, sw_lon=box.sw_lon, ne_lat=box.ne_lat, ne_lon=box.ne_lon
        )
        context = f"Nearby stations around {lat:.5f},{lon:.5f}"
        stations = await self._call(context, lambda client: client.get_nearby_stations(bounds))
        found = (map_station_to_discovered(s, lat, lon) for s in stations)
        nearby = [s for s in found if s is not None and s.distance_m <= radius_m]
        return sorted(nearby, key=lambda s: s.distance_m)

    async def keep_alive(self) -> None:
        """Turn the session into a long-lived one, as the phone app does.

        A browser session expires 2 hours after login. ChargePoint's mobile API answers any
        authenticated call with the same session cookie valid for 6 months, extending it.
        """

        async def refresh(client: ChargePoint) -> None:
            url = client.global_config.endpoints.webservices_endpoint / "mobileapi/v5"
            async with client.session.post(url, json={"user_id": client.user_id}) as response:
                await response.read()
                if response.status == 401:
                    raise InvalidSession(response, "Session expired")
                if response.status != 200:
                    raise CommunicationError(response, "Failed to extend the session")
                cookie = response.cookies.get(_COULOMB_SESSION)
                if cookie is None:  # Only sent once, when the session is first extended.
                    logger.debug("Session refresh OK (already long-lived)")
                else:
                    logger.debug("Session extended (cookie max-age {} s)", cookie["max-age"])

        await self._call("Session refresh", refresh)

    async def aclose(self) -> None:
        self._auth.save(self._client)  # The server refreshes the token on every response.
        for session in [*self._retired_sessions, self._client.session]:
            await session.close()

    async def _call[T](self, context: str, op: Callable[[ChargePoint], Awaitable[T]]) -> T:
        client = self._client
        try:
            return await self._attempt(context, op, client)
        except InvalidSession:
            logger.info("ChargePoint session expired, logging in again")
        client = await self._relogin(client)
        try:
            return await self._attempt(context, op, client)
        except InvalidSession as exc:
            msg = "ChargePoint rejected the session right after logging in again."
            raise AuthError(msg) from exc

    async def _attempt[T](
        self, context: str, op: Callable[[ChargePoint], Awaitable[T]], client: ChargePoint
    ) -> T:
        _last_raw_body.set(None)
        try:
            return await op(client)
        except InvalidSession:
            raise
        except DatadomeCaptcha as exc:
            raise AuthError(_DATADOME_HINT) from exc
        except CommunicationError as exc:
            if (blocked := _classify_forbidden(exc)) is not None:
                raise blocked from exc
            msg = f"{context}: ChargePoint returned HTTP {exc.response.status} ({exc.message})"
            raise StationUnreachableError(msg) from exc
        except (aiohttp.ClientError, TimeoutError) as exc:
            msg = f"{context}: network error talking to ChargePoint: {describe_network_error(exc)}"
            raise StationUnreachableError(msg) from exc
        except (ValidationError, KeyError, TypeError) as exc:
            raise _parse_failure(
                context, f"{type(exc).__name__}: {exc}", _last_raw_body.get()
            ) from exc

    async def _relogin(self, stale: ChargePoint) -> ChargePoint:
        async with self._relogin_lock:
            if self._client is stale:  # Not already replaced by a concurrent request.
                self._client = await self._auth.login(allow_tokens=False)
                self._retired_sessions.append(stale.session)
            return self._client


@asynccontextmanager
async def open_chargepoint_provider(
    credentials: Credentials, cache_path: Path | None
) -> AsyncGenerator[ChargePointProvider]:
    authenticator = _Authenticator(credentials, cache_path)
    provider = ChargePointProvider(authenticator, await authenticator.login())
    try:
        yield provider
    finally:
        await provider.aclose()
