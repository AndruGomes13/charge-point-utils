class CpFreeError(Exception):
    """Base class for errors reported to the user without a traceback."""


class ConfigError(CpFreeError):
    """The config file is missing, unreadable or invalid."""


class UnknownLocationError(ConfigError):
    """A location key that is not in the config."""


class AuthError(CpFreeError):
    """Missing credentials, or the network rejected them."""


class AccessBlockedError(CpFreeError):
    """The network refuses all our requests (e.g. a firewall rule). Fatal for the whole run."""


class ProviderError(CpFreeError):
    """The charging network could not answer a request."""


class StationUnreachableError(ProviderError):
    """One station's status could not be fetched (network error, HTTP error, unknown ID)."""


class ResponseParseError(ProviderError):
    """A response did not have the expected shape, usually because the unofficial API changed."""
