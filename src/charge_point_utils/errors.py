import re

import aiohttp

# A ChargePoint session token: 32 hex characters, usually followed by "#…" or "%23…".
_TOKEN_PATTERN = re.compile(r"[0-9a-fA-F]{32}(?:(?:#|%23)[^\s'\",;]*)?")


def describe_network_error(error: BaseException) -> str:
    """Describe a network error without its request headers, which carry the session token.

    The repr() of aiohttp's ClientResponseError (and subclasses such as ContentTypeError)
    includes the full request headers, so only the type, status and message are kept.
    """
    if isinstance(error, aiohttp.ClientResponseError):
        return f"{type(error).__name__} (HTTP {error.status}: {error.message})"
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


def redact_secrets(text: str) -> str:
    """Last line of defense before an error is shown, logged or returned over HTTP."""
    return _TOKEN_PATTERN.sub("[redacted]", text)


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
