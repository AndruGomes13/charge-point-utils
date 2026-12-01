from pathlib import Path

import pytest

from charge_point_utils.config import AppConfig, load_config, load_credentials, parse_config
from charge_point_utils.errors import AuthError, ConfigError, UnknownLocationError

REPO_CONFIG = Path(__file__).parent.parent / "config.toml"

MULTI_LOCATION = """
default_location = "roble"

[settings]
poll_interval_minutes = 5
discovery_radius_m = 150

[notifications]
ntfy_topic = "cpfree-test-topic"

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

[locations.hq.settings]
poll_interval_minutes = 3

[[locations.hq.stations]]
device_id = 910001
name = "P1, row A"
"""


def multi() -> AppConfig:
    return parse_config(MULTI_LOCATION)


def test_example_config_is_valid() -> None:
    config, path = load_config(REPO_CONFIG)
    assert path == REPO_CONFIG
    key, roble = config.resolve_location(None)
    assert key == "roble"
    assert roble.name == "Roble Field Garage (Stanford)"
    assert roble.lat == pytest.approx(37.4263, abs=1e-3)
    assert roble.lon == pytest.approx(-122.1760, abs=1e-3)
    assert config.settings_for("roble").discovery_radius_m == 250
    assert config.settings_for("roble").poll_interval_minutes == 5


def test_multiple_locations() -> None:
    config = multi()
    assert list(config.locations) == ["roble", "hq"]
    roble = config.locations["roble"]
    assert [s.device_id for s in roble.stations] == [900001, 900002]
    assert roble.stations[0].name == "Level 1, near stairs"
    assert roble.stations[1].name is None
    key, hq = config.resolve_location("hq")
    assert key == "hq"
    assert hq.stations[0].name == "P1, row A"
    assert config.notifications.ntfy_topic == "cpfree-test-topic"


def test_per_location_settings_override_globals() -> None:
    config = multi()
    assert config.settings_for("hq").poll_interval_minutes == 3
    assert config.settings_for("hq").discovery_radius_m == 150  # Not overridden.
    assert config.settings_for("roble").poll_interval_minutes == 5


def test_default_location() -> None:
    assert multi().resolve_location(None)[0] == "roble"


def test_single_location_is_implicit_default() -> None:
    config = parse_config('[locations.only]\nname = "Only"\nlat = 1\nlon = 2\n')
    assert config.resolve_location(None)[0] == "only"


def test_no_default_with_several_locations() -> None:
    text = MULTI_LOCATION.replace('default_location = "roble"', "")
    with pytest.raises(UnknownLocationError, match="No location given"):
        parse_config(text).resolve_location(None)


def test_unknown_location_lists_known_keys() -> None:
    with pytest.raises(UnknownLocationError, match=r"'nope'.*roble, hq"):
        multi().resolve_location("nope")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("lat = 37.42634", "lat = 137.0"), "locations.roble.lat"),
        (("poll_interval_minutes = 3", "poll_interval_minutes = 1"), "poll_interval_minutes"),
        (("device_id = 900002", "device_id = 900001"), "listed more than once"),
        (("device_id = 900002", "device_id = -5"), "device_id"),
        (('default_location = "roble"', 'default_location = "mars"'), "default_location 'mars'"),
        (('name = "Demo HQ"', 'nmae = "Demo HQ"'), "nmae"),  # Typos are errors.
        (("[locations.hq]", "[locations.HQ]"), "locations.HQ"),  # Keys are lower case.
        (('ntfy_topic = "cpfree-test-topic"', 'ntfy_topic = "has spaces"'), "ntfy_topic"),
    ],
)
def test_invalid_config(change: tuple[str, str], message: str) -> None:
    old, new = change
    assert old in MULTI_LOCATION
    with pytest.raises(ConfigError, match=message):
        parse_config(MULTI_LOCATION.replace(old, new))


def test_no_locations() -> None:
    with pytest.raises(ConfigError, match="locations"):
        parse_config("[settings]\npoll_interval_minutes = 5\n")


def test_invalid_toml() -> None:
    with pytest.raises(ConfigError, match="not valid TOML"):
        parse_config("[locations.roble\n")


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="No config file found"):
        load_config(tmp_path / "missing.toml")


def test_config_from_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "custom.toml"
    path.write_text(MULTI_LOCATION)
    monkeypatch.setenv("CPFREE_CONFIG", str(path))
    config, found = load_config()
    assert found == path
    assert "hq" in config.locations


def test_credentials_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # No stray .env file.
    monkeypatch.setenv("CP_USERNAME", " someone@example.com ")
    monkeypatch.setenv("CP_COULOMB_TOKEN", "Ab3d%3Fx#D???????#RNA-US\n")  # Pasted with a newline.
    monkeypatch.setenv("CP_PASSWORD", "")  # Empty means not set.
    credentials = load_credentials()
    assert credentials.username == "someone@example.com"
    assert credentials.coulomb_token is not None
    assert credentials.coulomb_token.get_secret_value() == "Ab3d%3Fx#D???????#RNA-US"
    assert credentials.password is None


def test_credentials_from_dotenv_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("CP_USERNAME", "CP_PASSWORD", "CP_COULOMB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "CP_USERNAME=someone@example.com\nCP_COULOMB_TOKEN='Ab3d#D???????#RNA-US'\n"
    )
    credentials = load_credentials()
    assert credentials.coulomb_token is not None
    assert credentials.coulomb_token.get_secret_value() == "Ab3d#D???????#RNA-US"


def test_missing_username(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CP_USERNAME", "  ")
    with pytest.raises(AuthError, match="CP_USERNAME"):
        load_credentials()
