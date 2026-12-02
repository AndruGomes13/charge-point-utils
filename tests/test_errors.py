"""No error text may carry the ChargePoint session token."""

import aiohttp
import pytest
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

from charge_point_utils.errors import describe_network_error, redact_secrets

FAKE_TOKEN = "0123456789abcdef0123456789abcdef%23Dfeedbeef"


def content_type_error() -> aiohttp.ContentTypeError:
    headers = CIMultiDictProxy(
        CIMultiDict({"Cookie": f"coulomb_sess={FAKE_TOKEN}", "cp-session-token": FAKE_TOKEN})
    )
    info = aiohttp.RequestInfo(URL("https://mc.chargepoint.com/x"), "GET", headers)
    return aiohttp.ContentTypeError(info, (), status=200, message="Attempt to decode JSON")


def test_repr_of_aiohttp_errors_leaks_the_token() -> None:
    assert FAKE_TOKEN in repr(content_type_error())  # Why describe_network_error exists.


def test_describe_network_error_omits_request_headers() -> None:
    text = describe_network_error(content_type_error())
    assert FAKE_TOKEN not in text
    assert text == "ContentTypeError (HTTP 200: Attempt to decode JSON)"


def test_describe_other_network_errors() -> None:
    assert describe_network_error(TimeoutError()) == "TimeoutError"
    assert describe_network_error(aiohttp.ClientError("boom")) == "ClientError: boom"


@pytest.mark.parametrize(
    "token",
    [
        FAKE_TOKEN,
        "0123456789abcdef0123456789abcdef#Dfeedbeef#RNA-US",
        "0123456789abcdef0123456789abcdef",
    ],
)
def test_redact_secrets(token: str) -> None:
    text = redact_secrets(f"rejected coulomb_sess={token}; please retry")
    assert text == "rejected coulomb_sess=[redacted]; please retry"


def test_redact_secrets_keeps_ordinary_text() -> None:
    text = "Station 126679: HTTP 404 (device 16331171)"
    assert redact_secrets(text) == text
