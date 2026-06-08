"""
Cisco IOS / IOS-XE configuration collector.

Connects via SSH using Netmiko, disables paging, pulls `show running-config`,
strips volatile noise lines, and returns a CollectionResult with the raw config
text and timing metadata.

Use this module as the reference implementation when adding a new vendor:
subclass BaseCollector, set DEVICE_TYPE, implement collect().
"""

from __future__ import annotations

import logging
import time

from netmiko import ConnectHandler
from netmiko.exceptions import (
    NetmikoAuthenticationException,
    NetmikoTimeoutException,
)

from collectors.base import BaseCollector, CollectionError, CollectionResult

logger = logging.getLogger(__name__)

# Lines that change on every poll and would produce false-positive diffs.
# Keep this list conservative — only omit lines with zero semantic value.
_NOISE_PREFIXES: tuple[str, ...] = (
    "ntp clock-period ",          # auto-updated by NTP daemon
    "! Last configuration change at ",
    "! NVRAM config last updated at ",
)


class CiscoIOSCollector(BaseCollector):
    """
    Collects the running configuration from Cisco IOS and IOS-XE devices.

    Netmiko device_type: ``cisco_ios``
    Config command:      ``show running-config``

    For IOS-XE devices the same command and device type work without changes.
    If you need IOS-XR or NX-OS support, subclass this collector and override
    DEVICE_TYPE (and optionally the config command inside collect()).
    """

    DEVICE_TYPE = "cisco_ios"

    # -----------------------------------------------------------------
    # Public interface
    # -----------------------------------------------------------------

    def collect(self, device) -> CollectionResult:
        """
        Open an SSH session, pull the running config, and return it.

        Args:
            device: ORM Device instance.  Expected attributes:
                      hostname         – used only for log messages
                      ip_address       – management IP or FQDN
                      port             – SSH port (falls back to 22)
                      username         – SSH login
                      decrypted_password – plain-text password (decrypted by the
                                           caller before passing the device in)

        Returns:
            CollectionResult(config_text, collection_time_ms)

        Raises:
            CollectionError: wraps any Netmiko or network-level failure so the
                             scheduler can catch a single exception type.
        """
        logger.info("Connecting to %s (%s:%s)", device.hostname, device.ip_address, device.port or 22)
        start = time.monotonic()

        connection_params = {
            "device_type": self.DEVICE_TYPE,
            "host": device.ip_address,
            "port": device.port or 22,
            "username": device.username,
            "password": device.decrypted_password,
            "timeout": 30,          # TCP connect + login timeout (seconds)
            "session_log": None,    # suppress verbose Netmiko session file
        }

        try:
            with ConnectHandler(**connection_params) as conn:
                self._disable_paging(conn)
                raw = conn.send_command(
                    "show running-config",
                    read_timeout=60,    # large configs on busy devices can be slow
                    strip_prompt=True,
                    strip_command=True,
                )
        except NetmikoAuthenticationException as exc:
            raise CollectionError(
                f"Authentication failed for {device.hostname}: {exc}"
            ) from exc
        except NetmikoTimeoutException as exc:
            raise CollectionError(
                f"Timeout connecting to {device.hostname}: {exc}"
            ) from exc
        except Exception as exc:
            raise CollectionError(
                f"Unexpected error collecting {device.hostname}: {exc}"
            ) from exc

        elapsed_ms = int((time.monotonic() - start) * 1000)
        config = self._clean(raw)
        line_count = config.count("\n") + 1

        logger.info(
            "Collected %s — %d lines in %d ms",
            device.hostname,
            line_count,
            elapsed_ms,
        )

        return CollectionResult(
            config_text=config,
            collection_time_ms=elapsed_ms,
        )

    # -----------------------------------------------------------------
    # Private helpers
    # -----------------------------------------------------------------

    @staticmethod
    def _disable_paging(conn) -> None:
        """Send ``terminal length 0`` so the full config arrives without --More-- prompts."""
        conn.send_command("terminal length 0", expect_string=r"#")

    @staticmethod
    def _clean(raw: str) -> str:
        """
        Strip noise lines that change on every poll without reflecting a real
        config change.  This keeps the Git diff signal-to-noise ratio high.
        """
        lines = [
            line for line in raw.splitlines()
            if not any(line.startswith(prefix) for prefix in _NOISE_PREFIXES)
        ]
        return "\n".join(lines).strip()
