class CpFreeError(Exception):
    """Base class for errors reported to the user without a traceback."""


class ConfigError(CpFreeError):
    pass


class UnknownLocationError(ConfigError):
    pass


class AuthError(CpFreeError):
    pass


class AccessBlockedError(CpFreeError):
    """The network refuses all our requests (e.g. a firewall rule). Fatal for the whole run."""


class ProviderError(CpFreeError):
    pass


class StationUnreachableError(ProviderError):
    """One station's status could not be fetched (network error, HTTP error, unknown ID)."""


class ResponseParseError(ProviderError):
    """A response did not have the expected shape, usually because the unofficial API changed."""
