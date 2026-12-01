# Only what charge_point_utils uses. The library's `@_require_login` decorator is untyped,
# which erases the return types of these methods; the signatures below mirror client.py 2.3.x.
import aiohttp
from python_chargepoint.global_config import ZoomBounds
from python_chargepoint.types import MapFilter, MapStation, StationInfo

class ChargePoint:
    @classmethod
    async def create(
        cls,
        username: str,
        coulomb_token: str = "",
        session: aiohttp.ClientSession | None = None,
        user_agent: str | None = None,
    ) -> ChargePoint: ...
    @property
    def session(self) -> aiohttp.ClientSession: ...
    @property
    def coulomb_token(self) -> str | None: ...
    async def close(self) -> None: ...
    async def login_with_password(self, password: str) -> None: ...
    async def get_station(self, device_id: int) -> StationInfo: ...
    async def get_nearby_stations(
        self, bounds: ZoomBounds, station_filter: MapFilter | None = None
    ) -> list[MapStation]: ...
