# charge-point-utils

`cpfree` checks which ChargePoint stations at a parking location are **fully free**, meaning every port is available. Most stations have two ports that share power, so picking a fully free station means you don't share power with another car.

> [!NOTE]
> **`python-chargepoint` comes from a fork for now.** Since 2026-11-30, ChargePoint's firewall (Cloudflare) blocks the User-Agent that the PyPI release 2.3.2 sends ([upstream issue #23](https://github.com/mbillow/python-chargepoint/issues/23)). `pyproject.toml` pins `[tool.uv.sources]` to a commit of [AndruGomes13/python-chargepoint](https://github.com/AndruGomes13/python-chargepoint/tree/fix-user-agent) that carries the upstream fix, [PR #24](https://github.com/mbillow/python-chargepoint/pull/24). Once a fixed release is on PyPI, delete the `[tool.uv.sources]` entry, raise the requirement to that version, and run `uv lock && uv sync`. If the firewall block returns, `cpfree` detects it and says so (exit code 4).

ChargePoint has no public API for drivers. `cpfree` uses the unofficial [`python-chargepoint`](https://github.com/mbillow/python-chargepoint) library, which calls the same API as the mobile app and logs in with your normal driver account. Use it at your own risk, and keep the polling gentle.

## Setup

Requires [uv](https://docs.astral.sh/uv/) (`brew install uv`). uv installs the Python version from `.python-version` (3.12).

```bash
uv sync                                  # Create .venv and install everything.
uv run cpfree status --mock              # Try it with built-in fake data, no login needed.
```

Credentials come only from environment variables (or a `.env` file in the current directory, which is git-ignored):

```bash
export CP_USERNAME="you@example.com"
export CP_PASSWORD="..."
```

ChargePoint's bot protection (Datadome) usually blocks password logins from scripts, so expect to need a session token. `cpfree` says so when it happens:

1. Log in at <https://driver.chargepoint.com> in a browser.
2. In the developer tools, go to **Application → Cookies → https://driver.chargepoint.com** and copy the value of `coulomb_sess`.
3. Put it in `.env` as `CP_COULOMB_TOKEN='<value>'`, or `export` it in the shell the same way. Use **single quotes**: the value contains `#` and `?`, which are special without quotes. Don't log out of that browser session, which may invalidate the token. Closing the window is fine.

After a successful login, the session token is cached in `~/.cache/cpfree/session.json` (mode 0600, or under `$XDG_CACHE_HOME`), so later runs don't log in again. Delete that file to force a fresh login. If the cached session expires, `cpfree` falls back to `CP_COULOMB_TOKEN`, then `CP_PASSWORD`.

## Usage

```bash
uv run cpfree discover               # List stations near the default location, with a config snippet.
uv run cpfree discover roble --radius 400

uv run cpfree status                 # Check the default location.
uv run cpfree status roble
uv run cpfree status --all           # Check every configured location.

uv run cpfree watch                  # Poll every poll_interval_minutes; notify when a station frees up.
uv run cpfree watch roble --interval 3

uv run cpfree login                  # Check the login and extend the session (for cron).
uv run cpfree serve                  # HTTP endpoint for the iPhone Shortcut (see HOSTING.md).

uv run cpfree status -v              # Debug logs.
uv run cpfree status --config ~/my-cpfree.toml
```

`uv run` works from the project directory. To get `cpfree` on your `PATH` everywhere, run `uv tool install --editable .`.

Example `status` output:

```
Roble Field Garage (Stanford) [roble] at 15:15:34
  STATION                 DEVICE  PORTS                       VERDICT
  Level 1, near stairs    900001  1:available, 2:available    FULLY FREE
  Level 1, ramp           900002  1:in use, 2:available       PARTIAL
  Level 2, near elevator  900005  1:in use, 2:in use          IN USE
  Level 2, far end        900004  1:unreachable, 2:available  UNKNOWN
  1 of 4 stations fully free: Level 1, near stairs
```

Results go to stdout and diagnostics to stderr, so `cpfree status > out.txt` captures only the table.

### From an iPhone (Home Screen icon)

`status --compact` prints a short summary that fits a phone screen:

```
Roble Field Garage (Stanford) · 15:45

✅ Free (2):
LL1-10
LL2-14

🟡 One port open (6):
LL1-1
LL1-11
...

🔴 In use: 18
```

To run it from a Home Screen icon, have an iOS Shortcut run it over SSH on a Mac that's awake. Tailscale makes the Mac reachable from anywhere.

1. On the Mac, turn on **System Settings → General → Sharing → Remote Login**. Put the Mac and the iPhone on the same Tailscale network.
2. In the Shortcuts app on the iPhone, create a shortcut with one action, **Run Script over SSH**:
   - **Host:** the Mac's Tailscale name, e.g. `my-mac.tailXXXX.ts.net`. **Port:** 22. **User:** your Mac username.
   - **Authentication:** SSH Key. Tap **ed25519 Key** to generate one, then **Share Public Key** and append it to `~/.ssh/authorized_keys` on the Mac.
   - **Script:** `cd ~/Repos/charge-point-utils && .venv/bin/cpfree status --compact 2>&1; exit 0`

     `2>&1` shows errors (e.g. an expired token) in the result. `exit 0` stops Shortcuts from treating "nothing free" (exit code 1) as a failure.
3. Add a **Show Result** action, name the shortcut (e.g. "Chargers"), then **Share → Add to Home Screen**. "Hey Siri, Chargers" works too.

The shortcut fails while the Mac is asleep, for example with the lid closed. For reliable access, run it on an always-on machine at home (a Raspberry Pi, a Mac mini): see [HOSTING.md](HOSTING.md). Avoid cloud servers: ChargePoint's bot protection is much stricter with datacenter IP addresses.

### Verdicts

| Verdict | Meaning |
|---|---|
| `FULLY FREE` | Every port is available. |
| `PARTIAL` | At least one port is available and at least one is in use, so you would share power. |
| `IN USE` | No port is available. |
| `UNKNOWN` | The status can't be confirmed: the station could not be fetched, or no port is in use but some port is unreachable or reports an unknown status. A port that comes back online could share power, so this is never counted as free. |

### Exit codes

| Code | Meaning |
|---|---|
| 0 | `status`: at least one station is fully free (with `--all`: at any location). Other commands: success. |
| 1 | `status`: no station is fully free. |
| 2 | Bad config, unknown location, or invalid arguments. |
| 3 | Missing or rejected credentials. |
| 4 | ChargePoint unreachable, blocked, or answering in an unexpected shape. |
| 130 | Interrupted (Ctrl-C). |

For example: `cpfree status && say "a charger is free"`.

### Notifications (`watch`)

`watch` checks every N minutes (2 at least). It notifies when a station **becomes** fully free; stations that are already fully free on the first check are announced once. Each notification names the location and the stations.

- **Phone (ntfy.sh):** install the [ntfy app](https://ntfy.sh), subscribe to a topic, and set `ntfy_topic` in `[notifications]`. Topics are public to anyone who knows the name, so pick something unguessable.
- **macOS:** a desktop notification through `osascript`. With `desktop = "fallback"` (the default), it is used when no topic is set or the push fails. Use `"always"` for both, or `"never"` to turn it off.

## Configuration

`cpfree` reads the first config file it finds: `--config PATH`, then `$CPFREE_CONFIG`, then `./config.toml`, then `~/.config/cpfree/config.toml`. The file is validated at startup. Unknown keys (typos) and out-of-range values are errors that name the exact field. See [`config.toml`](config.toml) for the full example with Roble Field Garage.

```toml
default_location = "roble"            # Used when no location is given.

[settings]                            # Global defaults.
poll_interval_minutes = 5             # watch interval, at least 2.
discovery_radius_m = 150              # discover search radius.

[notifications]
ntfy_topic = "my-unguessable-topic"   # Optional.
ntfy_priority = "high"                # min, low, default, high, urgent
desktop = "fallback"                  # fallback, always, never

[locations.roble]                     # "roble" is the key you type.
name = "Roble Field Garage (Stanford)"
lat = 37.42634
lon = -122.17596

[locations.roble.settings]            # Optional per-location overrides.
discovery_radius_m = 250

[[locations.roble.stations]]
device_id = 1234567
name = "Level 2, near elevator"       # Optional; defaults to the name ChargePoint reports.
```

If a location has no `stations` listed, `status` and `watch` check every station that `discover` finds within its radius, and print a warning. Listing stations lets you choose which ones count and give them friendly names.

### Adding a new location

Only the config file changes:

1. Add a `[locations.<key>]` table with `name`, `lat` and `lon`. The key is lower case: letters, digits, `-` or `_`. To get coordinates, right-click the spot in Google Maps and click the numbers at the top of the menu.
2. Run `uv run cpfree discover <key>`. Increase `--radius` if the garage is large.
3. Paste the printed `[[locations.<key>.stations]]` entries into the config, then delete or rename them.
4. `uv run cpfree status <key>`.

## Development

```bash
uv run pytest                      # Tests; all use the mock provider or fixtures, never the API.
uv run ruff check --fix && uv run ruff format
uv run ty check                    # Strict type checking.
uv run deptry src                  # Unused or undeclared dependencies.
uv run pre-commit install          # Run all of the above on every commit (needs `git init`).
```

Tooling and conventions follow the team's python-starter template: uv, ruff, ty, deptry, pre-commit, cyclopts for the CLI, and loguru for all output.

### Layout

```
src/charge_point_utils/
  cli.py                    Commands, exit codes, wiring.
  config.py                 Pydantic models for config.toml; env credentials (pydantic-settings).
  models.py                 Domain models: PortState, Verdict, StationStatus, LocationReport...
  availability.py           Pure logic: raw port status -> PortState, port states -> Verdict.
  provider.py               StationProvider protocol.
  chargepoint_provider.py   The only module that imports python-chargepoint.
  mock_provider.py          Fixture-backed provider for --mock and tests.
  fixtures/mock_stations.json
  checker.py                Checks a location through any provider; the watch loop.
  notify.py                 ntfy.sh and macOS notifications.
  session_cache.py          Cached login session.
  output.py                 Tables, discovery snippet, logging setup.
typings/python_chargepoint/ Partial type stub (see below).
```

Everything outside `chargepoint_provider.py` sees only our pydantic models. To use another library or charging network, write a class with `get_station_status(device_id)` and `find_stations_near(lat, lon, radius_m)` that returns those models, and select it in `cli.open_provider`.

When the unofficial API changes shape, the raw response is logged at ERROR level along with the parse failure. A port status `cpfree` doesn't recognize shows as `unknown` and also logs the raw response. Add the new string to `_RAW_STATES` in `availability.py`.

### The mock data

`--mock` serves `fixtures/mock_stations.json`: six fake Roble stations (IDs 900001–900006) and two at a fake "HQ" (910001–910002). Each station has a list of port-status `snapshots` that successive checks step through. Station 900003 goes from in use, to partial, to fully free, which demonstrates `watch`.
