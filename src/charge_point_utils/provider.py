from typing import Protocol

from charge_point_utils.models import DiscoveredStation, StationStatus


class StationProvider(Protocol):
    """Access to a charging network. Implementations return only our own models.

    Raises:
        AuthError: Credentials are missing or rejected (fatal for the whole run).
        StationUnreachableError: One request failed; other stations may still work.
        ResponseParseError: The response had an unexpected shape (the raw body is logged).
    """

    async def get_station_status(self, device_id: int) -> StationStatus: ...

    async def find_stations_near(
        self, lat: float, lon: float, radius_m: float
    ) -> list[DiscoveredStation]:
        """Stations within `radius_m` of the point, nearest first."""
        ...

    async def keep_alive(self) -> None:
        """Extend the login session so later runs can reuse it (no-op if not needed)."""
        ...
