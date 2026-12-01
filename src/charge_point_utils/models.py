"""Domain models shared by providers, the availability logic and the CLI.

Providers translate whatever their backend returns into these models, so nothing outside a
provider ever sees raw API data.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PortState(StrEnum):
    AVAILABLE = "AVAILABLE"
    IN_USE = "IN_USE"
    UNREACHABLE = "UNREACHABLE"
    UNKNOWN = "UNKNOWN"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").lower()


class Verdict(StrEnum):
    FULLY_FREE = "FULLY_FREE"
    PARTIAL = "PARTIAL"
    IN_USE = "IN_USE"
    UNKNOWN = "UNKNOWN"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ")


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PortStatus(_Model):
    port_number: int = Field(ge=0)
    state: PortState
    raw_state: str
    """The status string exactly as the provider reported it, for diagnostics."""


class StationStatus(_Model):
    device_id: int = Field(gt=0)
    name: str | None = None
    """Name reported by the network, e.g. "ROBLE / LL1-2"."""
    ports: tuple[PortStatus, ...] = Field(min_length=1)
    fetched_at: datetime


class DiscoveredStation(_Model):
    device_id: int = Field(gt=0)
    name: str
    address: str | None = None
    latitude: float
    longitude: float
    port_count: int = Field(ge=0)
    distance_m: float = Field(ge=0)
    network: str | None = None


class StationReport(_Model):
    """Outcome of checking one station: its status, or why it could not be fetched."""

    device_id: int
    display_name: str
    verdict: Verdict
    status: StationStatus | None = None
    error: str | None = None


class LocationReport(_Model):
    key: str
    name: str
    checked_at: datetime
    stations: tuple[StationReport, ...]
    station_source: Literal["config", "discovered"] = "config"

    @property
    def fully_free(self) -> tuple[StationReport, ...]:
        return tuple(s for s in self.stations if s.verdict is Verdict.FULLY_FREE)
