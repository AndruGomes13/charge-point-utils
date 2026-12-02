import os
import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PositiveInt,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from charge_point_utils.errors import AuthError, ConfigError, UnknownLocationError

MIN_POLL_INTERVAL_MINUTES = 2
CONFIG_ENV_VAR = "CPFREE_CONFIG"

LocationKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=40)]
PollInterval = Annotated[int, Field(ge=MIN_POLL_INTERVAL_MINUTES, le=24 * 60)]
DiscoveryRadius = Annotated[int, Field(gt=0, le=5000)]


class _ConfigModel(BaseModel):
    # Unknown keys are errors, so a typo in config.toml is reported instead of silently ignored.
    model_config = ConfigDict(frozen=True, extra="forbid")


class Settings(_ConfigModel):
    poll_interval_minutes: PollInterval = 5
    discovery_radius_m: DiscoveryRadius = 150


class SettingsOverride(_ConfigModel):
    """Per-location settings; every field left unset falls back to the global `Settings`."""

    poll_interval_minutes: PollInterval | None = None
    discovery_radius_m: DiscoveryRadius | None = None


class Station(_ConfigModel):
    device_id: PositiveInt
    name: str | None = Field(default=None, min_length=1)
    """Friendly name, e.g. "Level 2, near elevator". Defaults to the name the network reports."""


class Location(_ConfigModel):
    name: str = Field(min_length=1)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    stations: tuple[Station, ...] = ()
    settings: SettingsOverride = SettingsOverride()

    @field_validator("stations")
    @classmethod
    def _unique_device_ids(cls, stations: tuple[Station, ...]) -> tuple[Station, ...]:
        seen: set[int] = set()
        for station in stations:
            if station.device_id in seen:
                msg = f"device_id {station.device_id} is listed more than once"
                raise ValueError(msg)
            seen.add(station.device_id)
        return stations


class NotificationSettings(_ConfigModel):
    ntfy_topic: Annotated[str, StringConstraints(pattern=r"^[-_A-Za-z0-9]{1,64}$")] | None = None
    """ntfy.sh topic to push to. Anyone who knows it can read it: pick something unguessable."""
    ntfy_server: HttpUrl = HttpUrl("https://ntfy.sh")
    ntfy_priority: Literal["min", "low", "default", "high", "urgent"] = "high"
    desktop: Literal["fallback", "always", "never"] = "fallback"
    """macOS notification: only when ntfy is unset or fails, always, or never."""


class AppConfig(_ConfigModel):
    default_location: LocationKey | None = None
    settings: Settings = Settings()
    notifications: NotificationSettings = NotificationSettings()
    locations: dict[LocationKey, Location] = Field(min_length=1)

    @model_validator(mode="after")
    def _default_location_exists(self) -> Self:
        if self.default_location is not None and self.default_location not in self.locations:
            msg = (
                f"default_location {self.default_location!r} is not one of the configured "
                f"locations: {', '.join(self.locations)}"
            )
            raise ValueError(msg)
        return self

    def resolve_location(self, key: str | None) -> tuple[str, Location]:
        """Return the location for `key`, or the default location when `key` is None."""
        if key is None:
            if self.default_location is not None:
                key = self.default_location
            elif len(self.locations) == 1:
                key = next(iter(self.locations))
            else:
                msg = (
                    "No location given and no default_location in the config. "
                    f"Pass one of: {', '.join(self.locations)}"
                )
                raise UnknownLocationError(msg)
        location = self.locations.get(key)
        if location is None:
            msg = f"Unknown location {key!r}. Configured locations: {', '.join(self.locations)}"
            raise UnknownLocationError(msg)
        return key, location

    def settings_for(self, key: str) -> Settings:
        """Global settings with the location's overrides applied."""
        overrides = self.locations[key].settings.model_dump(exclude_none=True)
        return self.settings.model_copy(update=overrides)


def config_search_paths(explicit: Path | None) -> list[Path]:
    if explicit is not None:
        return [explicit]
    paths: list[Path] = []
    if env_path := os.environ.get(CONFIG_ENV_VAR, ""):
        paths.append(Path(env_path))
    paths.append(Path("config.toml"))
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    paths.append(config_home / "cpfree" / "config.toml")
    return paths


def format_validation_error(error: ValidationError) -> str:
    lines: list[str] = []
    for detail in error.errors(include_url=False):
        where = ".".join(str(part) for part in detail["loc"]) or "(top level)"
        lines.append(f"  - {where}: {detail['msg']}")
    return "\n".join(lines)


def parse_config(text: str, source: str = "<string>") -> AppConfig:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"{source} is not valid TOML: {exc}"
        raise ConfigError(msg) from exc
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        msg = f"{source} is invalid:\n{format_validation_error(exc)}"
        raise ConfigError(msg) from exc


def load_config(explicit: Path | None = None) -> tuple[AppConfig, Path]:
    """Load and validate the first config file found.

    Search order: `explicit`, `$CPFREE_CONFIG`, `./config.toml`, `~/.config/cpfree/config.toml`.
    """
    candidates = config_search_paths(explicit)
    for path in candidates:
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                msg = f"Cannot read {path}: {exc}"
                raise ConfigError(msg) from exc
            return parse_config(text, source=str(path)), path
    msg = "No config file found. Looked in: " + ", ".join(str(p) for p in candidates)
    raise ConfigError(msg)


class Credentials(BaseSettings):
    """ChargePoint login, read from `CP_*` environment variables (or a local `.env` file)."""

    model_config = SettingsConfigDict(
        env_prefix="CP_", env_file=".env", extra="ignore", frozen=True
    )

    username: str = Field(min_length=1)
    password: SecretStr | None = None
    coulomb_token: SecretStr | None = None
    """Value of the `coulomb_sess` cookie, for when password login is blocked by a captcha."""

    @field_validator("username", "password", "coulomb_token", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """Trim pasted whitespace; treat `CP_PASSWORD=` (empty) as not set rather than ""."""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value


class ServerSettings(BaseSettings):
    """`cpfree serve` settings, read from `CPFREE_*` environment variables (or `.env`)."""

    model_config = SettingsConfigDict(
        env_prefix="CPFREE_", env_file=".env", extra="ignore", frozen=True
    )

    api_secret: SecretStr = Field(min_length=32)
    """Shared secret the iPhone Shortcut sends as `Authorization: Bearer <secret>`."""


def load_server_settings() -> ServerSettings:
    try:
        return ServerSettings()  # Fields are read from the environment.
    except ValidationError as exc:
        msg = (
            "Set CPFREE_API_SECRET (at least 32 characters, e.g. from `openssl rand -hex 32`) "
            "in the environment or .env:\n" + format_validation_error(exc)
        )
        raise ConfigError(msg) from exc


def load_credentials() -> Credentials:
    try:
        return Credentials()  # Fields are read from the environment.
    except ValidationError as exc:
        msg = (
            "ChargePoint credentials missing or invalid. Set CP_USERNAME and CP_PASSWORD "
            "(or CP_COULOMB_TOKEN) in the environment:\n" + format_validation_error(exc)
        )
        raise AuthError(msg) from exc
