"""Console output through loguru: results go to stdout, diagnostics to stderr."""

import logging
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record  # Only defined in loguru's type stubs.

from charge_point_utils.models import DiscoveredStation, LocationReport, Verdict

_OUTPUT_CHANNEL = "output"
_result = logger.bind(channel=_OUTPUT_CHANNEL)


def _is_result(record: "Record") -> bool:
    return bool(record["extra"].get("channel") == _OUTPUT_CHANNEL)


def _diagnostic_format(record: "Record") -> str:
    if record["level"].no >= logging.WARNING:
        return "<level>{level}</level>: {message}\n{exception}"
    return "<level>{message}</level>\n{exception}"


class _InterceptHandler(logging.Handler):
    """Forwards the stdlib logging of python-chargepoint to loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        logger.opt(exception=record.exc_info).log(level, "{}: {}", record.name, record.getMessage())


def setup_logging(*, verbose: bool) -> None:
    logger.remove()
    logger.add(sys.stdout, format="{message}", filter=_is_result, level="INFO", colorize=False)
    logger.add(
        sys.stderr,
        format=_diagnostic_format,
        filter=lambda record: not _is_result(record),
        level="DEBUG" if verbose else "INFO",
    )
    # The library logs request headers (including the session token) at DEBUG: keep WARNING.
    library_logger = logging.getLogger("chargepoint")
    library_logger.handlers = [_InterceptHandler()]
    library_logger.setLevel(logging.WARNING)
    library_logger.propagate = False


def emit(text: str) -> None:
    """Write a result to stdout."""
    _result.info("{}", text)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]], indent: str = "  ") -> str:
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    lines = [
        indent + "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        for row in [headers, *rows]
    ]
    return "\n".join(line.rstrip() for line in lines)


def format_location_report(report: LocationReport) -> str:
    checked = report.checked_at.astimezone().strftime("%H:%M:%S")
    lines = [f"{report.name} [{report.key}] at {checked}"]
    if not report.stations:
        lines.append("  No stations to check.")
        return "\n".join(lines)
    rows: list[list[str]] = []
    for station in report.stations:
        if station.status is None:
            ports = "error"
        else:
            ports = ", ".join(f"{p.port_number}:{p.state.label}" for p in station.status.ports)
        rows.append([station.display_name, str(station.device_id), ports, station.verdict.label])
    lines.append(_table(["STATION", "DEVICE", "PORTS", "VERDICT"], rows))
    lines.extend(f"  ! {s.display_name}: {s.error}" for s in report.stations if s.error is not None)
    free = report.fully_free
    summary = f"{len(free)} of {len(report.stations)} stations fully free"
    if free:
        summary += ": " + ", ".join(s.display_name for s in free)
    lines.append(f"  {summary}")
    return "\n".join(lines)


def format_compact_report(report: LocationReport) -> str:
    """Short summary for narrow screens (e.g. an iPhone Shortcut), names in config order."""
    checked = report.checked_at.astimezone().strftime("%H:%M")
    lines = [f"{report.name} · {checked}"]
    if not report.stations:
        lines.append("No stations to check.")
        return "\n".join(lines)

    def names(verdict: Verdict) -> list[str]:
        return [s.display_name for s in report.stations if s.verdict is verdict]

    free, partial = names(Verdict.FULLY_FREE), names(Verdict.PARTIAL)
    in_use, unknown = names(Verdict.IN_USE), names(Verdict.UNKNOWN)
    lines.append(f"{len(free)} free · {len(partial)} one port open · {len(in_use)} in use")
    # One station per line, grouped by verdict; stations in use are only counted.
    groups = [("✅", free), ("🟡", partial), ("⚪️", [f"{n} (unknown)" for n in unknown])]
    if not free:
        groups[0] = ("✅", ["No station fully free"])
    for marker, group in groups:
        if group:
            lines.append("")
            lines.extend(f"{marker} {name}" for name in group)
    return "\n".join(lines)


def format_discovery(key: str, stations: Sequence[DiscoveredStation], radius_m: float) -> str:
    if not stations:
        return f"No stations found within {radius_m:g} m. Try a larger --radius."
    rows = [
        [str(s.device_id), s.name, str(s.port_count), f"{s.distance_m:.0f} m", s.address or ""]
        for s in stations
    ]
    lines = [
        f"{len(stations)} station(s) within {radius_m:g} m:",
        _table(["DEVICE", "NAME", "PORTS", "DISTANCE", "ADDRESS"], rows),
        "",
        '# Paste into config.toml, then edit the names (e.g. "Level 2, near elevator"):',
    ]
    for s in stations:
        lines.extend(
            [
                f"[[locations.{key}.stations]]",
                f"device_id = {s.device_id}",
                f"name = {_toml_string(s.name)}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def _toml_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
