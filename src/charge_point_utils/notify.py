"""Notifications: ntfy.sh push to the phone, macOS notification as a fallback."""

import asyncio
from typing import Protocol

import aiohttp
from loguru import logger

from charge_point_utils.config import NotificationSettings
from charge_point_utils.errors import describe_network_error

_NTFY_PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}
_NTFY_TIMEOUT = aiohttp.ClientTimeout(total=15)

# Message and title are passed as arguments, so they need no AppleScript escaping.
_APPLESCRIPT = (
    "on run argv",
    'display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"',
    "end run",
)


class Notifier(Protocol):
    async def notify(self, title: str, message: str) -> None: ...


class DefaultNotifier:
    def __init__(self, settings: NotificationSettings) -> None:
        self._settings = settings

    async def notify(self, title: str, message: str) -> None:
        logger.success("{}: {}", title, message.replace("\n", ", "))
        pushed = await self._push_ntfy(title, message)
        desktop = self._settings.desktop
        if desktop == "always" or (desktop == "fallback" and not pushed):
            await send_macos_notification(title, message)

    async def _push_ntfy(self, title: str, message: str) -> bool:
        topic = self._settings.ntfy_topic
        if topic is None:
            return False
        # JSON publishing (POST to the server root) supports non-ASCII titles, unlike headers.
        payload = {
            "topic": topic,
            "title": title,
            "message": message,
            "priority": _NTFY_PRIORITIES[self._settings.ntfy_priority],
            "tags": ["electric_plug"],
        }
        url = str(self._settings.ntfy_server)
        try:
            async with (
                aiohttp.ClientSession(timeout=_NTFY_TIMEOUT) as session,
                session.post(url, json=payload) as response,
            ):
                if response.status >= 400:
                    body = await response.text()
                    logger.warning("ntfy push failed (HTTP {}): {}", response.status, body)
                    return False
        except (aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("ntfy push failed: {}", describe_network_error(exc))
            return False
        logger.debug("Pushed notification to ntfy topic {}", topic)
        return True


async def send_macos_notification(title: str, message: str) -> bool:
    args = [arg for line in _APPLESCRIPT for arg in ("-e", line)]
    try:
        process = await asyncio.create_subprocess_exec(
            "osascript",
            *args,
            title,
            message,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        logger.warning("osascript not found: desktop notifications need macOS")
        return False
    _, stderr = await process.communicate()
    if process.returncode != 0:
        logger.warning("Desktop notification failed: {}", stderr.decode(errors="replace").strip())
        return False
    return True
