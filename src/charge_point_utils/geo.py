import math

from pydantic import BaseModel, ConfigDict

EARTH_RADIUS_M = 6_371_000.0


class BoundingBox(BaseModel):
    model_config = ConfigDict(frozen=True)

    sw_lat: float
    sw_lon: float
    ne_lat: float
    ne_lon: float


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in meters."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def bounding_box(lat: float, lon: float, radius_m: float) -> BoundingBox:
    """Smallest lat/lon box containing the circle of `radius_m` around the point."""
    dlat = math.degrees(radius_m / EARTH_RADIUS_M)
    dlon = dlat / max(math.cos(math.radians(lat)), 1e-6)
    return BoundingBox(sw_lat=lat - dlat, sw_lon=lon - dlon, ne_lat=lat + dlat, ne_lon=lon + dlon)
