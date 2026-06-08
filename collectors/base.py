"""
Base types for all vendor collectors.

Every collector module must:
  1. Import BaseCollector, CollectionResult, and CollectionError from here.
  2. Define a class that inherits BaseCollector.
  3. Set the DEVICE_TYPE class attribute to the matching Netmiko device type.
  4. Implement collect(device) -> CollectionResult.
  5. Register the class in collectors/__init__.py.

See collectors/cisco_ios.py for the reference implementation.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data transfer objects
# ---------------------------------------------------------------------------


@dataclass
class CollectionResult:
    """
    Returned by every BaseCollector.collect() call.

    Attributes:
        config_text:        Full running configuration as a single string.
        collection_time_ms: Wall-clock time spent on the SSH session (ms).
    """

    config_text: str
    collection_time_ms: int

    @property
    def lines_total(self) -> int:
        """Number of lines in the collected config — used when writing a Snapshot row."""
        return self.config_text.count("\n") + 1 if self.config_text else 0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class CollectionError(Exception):
    """
    Raised by any collector when it cannot retrieve the device config.

    Wrap all vendor-specific or transport-level exceptions in this type so
    the scheduler has a single exception to catch regardless of vendor.
    Always chain the original exception with ``raise CollectionError(...) from exc``
    so the full traceback is preserved for debugging.
    """


# ---------------------------------------------------------------------------
# Abstract base class
# ---------------------------------------------------------------------------


class BaseCollector(ABC):
    """
    Abstract base for all vendor-specific SSH collectors.

    Subclasses MUST define:
        DEVICE_TYPE (str): Netmiko device_type string (e.g. ``"cisco_ios"``).
        collect(device):    Pull the running config and return a CollectionResult.

    Subclasses MAY override:
        validate(device):   Pre-flight check before opening the SSH session.
                            Raise CollectionError for any obviously invalid input.
    """

    DEVICE_TYPE: str = ""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if not getattr(cls, "DEVICE_TYPE", ""):
            raise TypeError(f"{cls.__name__} must define a non-empty DEVICE_TYPE class attribute")

    @abstractmethod
    def collect(self, device) -> CollectionResult:
        """
        Open an SSH session, retrieve the running config, and return it.

        Args:
            device: ORM Device instance.  The caller is responsible for
                    decrypting the password before passing the device in
                    (set device.decrypted_password before calling).

        Returns:
            CollectionResult with config_text and collection_time_ms populated.

        Raises:
            CollectionError: on any connectivity, authentication, or
                             command-execution failure.
        """

    def validate(self, device) -> None:
        """
        Optional pre-flight validation before the SSH session is opened.

        The default implementation checks that the minimum required attributes
        are present and non-empty.  Override to add vendor-specific checks.

        Raises:
            CollectionError: if validation fails.
        """
        missing = [
            attr for attr in ("hostname", "ip_address", "username", "decrypted_password")
            if not getattr(device, attr, None)
        ]
        if missing:
            raise CollectionError(
                f"Device {getattr(device, 'hostname', '<unknown>')} is missing "
                f"required attributes: {', '.join(missing)}"
            )

    def safe_collect(self, device) -> CollectionResult | None:
        """
        Runs validate() then collect(), catching CollectionError so the caller
        never raises.  Logs the error and returns None on failure.

        Use this in the scheduler where a single device failure must not abort
        the whole collection run.
        """
        try:
            self.validate(device)
            return self.collect(device)
        except CollectionError as exc:
            logger.error("Collection failed for %s: %s", getattr(device, "hostname", "?"), exc)
            return None
