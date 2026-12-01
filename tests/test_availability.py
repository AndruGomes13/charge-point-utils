import pytest

from charge_point_utils.availability import compute_verdict, parse_port_state
from charge_point_utils.models import PortState, Verdict

A, U, X, Q = PortState.AVAILABLE, PortState.IN_USE, PortState.UNREACHABLE, PortState.UNKNOWN


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([A, A], Verdict.FULLY_FREE),
        ([A], Verdict.FULLY_FREE),
        ([A, A, A, A], Verdict.FULLY_FREE),
        ([A, U], Verdict.PARTIAL),
        ([U, A], Verdict.PARTIAL),
        ([A, U, Q], Verdict.PARTIAL),
        ([U, U], Verdict.IN_USE),
        ([U, X], Verdict.IN_USE),
        ([U, Q], Verdict.IN_USE),
        ([A, X], Verdict.UNKNOWN),  # The other port may come back and share power.
        ([A, Q], Verdict.UNKNOWN),
        ([X, X], Verdict.UNKNOWN),
        ([Q, Q], Verdict.UNKNOWN),
        ([], Verdict.UNKNOWN),
    ],
)
def test_compute_verdict(states: list[PortState], expected: Verdict) -> None:
    assert compute_verdict(states) is expected


def test_compute_verdict_accepts_any_iterable() -> None:
    assert compute_verdict(s for s in (A, A)) is Verdict.FULLY_FREE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("available", PortState.AVAILABLE),
        ("AVAILABLE", PortState.AVAILABLE),
        (" Available ", PortState.AVAILABLE),
        ("in_use", PortState.IN_USE),
        ("In Use", PortState.IN_USE),
        ("in-use", PortState.IN_USE),
        ("charging", PortState.IN_USE),
        ("unreachable", PortState.UNREACHABLE),
        ("unknown", PortState.UNKNOWN),
        ("", None),
        ("some_new_status", None),
    ],
)
def test_parse_port_state(raw: str, expected: PortState | None) -> None:
    assert parse_port_state(raw) is expected


def test_labels() -> None:
    assert Verdict.FULLY_FREE.label == "FULLY FREE"
    assert PortState.IN_USE.label == "in use"
