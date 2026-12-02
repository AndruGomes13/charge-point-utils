"""End-to-end CLI runs against the mock provider."""

from pathlib import Path

import pytest

from charge_point_utils.cli import ExitCode, app

CONFIG = """
default_location = "roble"

[locations.roble]
name = "Roble Field Garage"
lat = 37.42634
lon = -122.17596

[[locations.roble.stations]]
device_id = 900001
name = "Level 1, near stairs"

[[locations.roble.stations]]
device_id = 900002

[locations.hq]
name = "Demo HQ"
lat = 37.3881
lon = -122.0825

[[locations.hq.stations]]
device_id = 910001

[[locations.hq.stations]]
device_id = 910002
"""


@pytest.fixture
def config_path(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    return path


def run(*args: str) -> object:
    return app(list(args), exit_on_error=False, result_action="return_value")


def test_status_default_location_has_a_free_station(
    config_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("status", "--mock", "--config", str(config_path)) == ExitCode.FREE
    out = capsys.readouterr().out
    assert "Roble Field Garage [roble]" in out
    assert "Level 1, near stairs" in out
    assert "FULLY FREE" in out
    assert "PARTIAL" in out


def test_status_exit_code_1_when_nothing_is_free(
    config_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("status", "hq", "--mock", "--config", str(config_path)) == ExitCode.NONE_FREE
    assert "0 of 2 stations fully free" in capsys.readouterr().out


def test_status_all_locations(config_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("status", "--all", "--mock", "--config", str(config_path)) == ExitCode.FREE
    out = capsys.readouterr().out
    assert "[roble]" in out
    assert "[hq]" in out


def test_unknown_location(config_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("status", "mars", "--mock", "--config", str(config_path)) == ExitCode.CONFIG_ERROR
    assert "Unknown location 'mars'" in capsys.readouterr().err


def test_watch_rejects_short_interval(config_path: Path) -> None:
    result = run("watch", "--interval", "1", "--mock", "--config", str(config_path))
    assert result == ExitCode.CONFIG_ERROR


def test_discover_prints_config_snippet(
    config_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("discover", "roble", "--mock", "--config", str(config_path)) == ExitCode.FREE
    out = capsys.readouterr().out
    assert "[[locations.roble.stations]]" in out
    assert "device_id = 900001" in out
    assert "910001" not in out  # HQ is far away.


def test_missing_credentials_without_mock(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in ("CP_USERNAME", "CP_PASSWORD", "CP_COULOMB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # No stray .env file.
    assert run("status", "--config", str(config_path)) == ExitCode.AUTH_ERROR


def test_status_compact(config_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    result = run("status", "--compact", "--mock", "--config", str(config_path))
    assert result == ExitCode.FREE
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("Roble Field Garage · ")
    assert lines[1:] == [
        "",
        "✅ Free (1):",
        "Level 1, near stairs",
        "",
        "🟡 One port open (1):",
        "MOCK ROBLE / LL1-2",
        "",
        "🔴 In use: 0",
    ]
    assert max(len(line) for line in lines) <= 45  # Fits an iPhone screen.


def test_status_compact_when_nothing_is_free(
    config_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = run("status", "hq", "--compact", "--mock", "--config", str(config_path))
    assert result == ExitCode.NONE_FREE
    out = capsys.readouterr().out
    assert "✅ Free (0):\nnone\n" in out
    assert "🟡 One port open (1):\nMOCK HQ / P1-B\n" in out
    assert "🔴 In use: 1" in out
    assert "P1-A" not in out  # In use: counted, not listed.


def test_login_mock() -> None:
    assert run("login", "--mock") == ExitCode.FREE


def test_login_without_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("CP_USERNAME", "CP_PASSWORD", "CP_COULOMB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    assert run("login") == ExitCode.AUTH_ERROR
