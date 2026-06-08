"""
Collector registry — maps Netmiko device_type strings to collector classes.

Usage::

    from collectors import get_collector

    collector = get_collector(device.vendor)   # e.g. "cisco_ios"
    result    = collector.safe_collect(device)

To add a new vendor:
  1. Create collectors/<vendor>.py and subclass BaseCollector.
  2. Import the class below and add it to _REGISTRY.
"""

from __future__ import annotations

from collectors.base import BaseCollector, CollectionError, CollectionResult
from collectors.cisco_ios import CiscoIOSCollector

__all__ = [
    "BaseCollector",
    "CollectionError",
    "CollectionResult",
    "get_collector",
]

# Maps the vendor string stored in the devices table to the collector class.
# Keys must match the vendor values accepted by manage.py add-device.
_REGISTRY: dict[str, type[BaseCollector]] = {
    "cisco_ios":  CiscoIOSCollector,
    "cisco_xe":   CiscoIOSCollector,   # IOS-XE uses the same collector
}


def get_collector(vendor: str) -> BaseCollector:
    """
    Return an instantiated collector for the given vendor string.

    Args:
        vendor: Value from the devices.vendor column (e.g. ``"cisco_ios"``).

    Returns:
        A ready-to-use BaseCollector instance.

    Raises:
        CollectionError: if the vendor string is not registered.
    """
    cls = _REGISTRY.get(vendor)
    if cls is None:
        supported = ", ".join(sorted(_REGISTRY))
        raise CollectionError(
            f"No collector registered for vendor '{vendor}'. "
            f"Supported vendors: {supported}"
        )
    return cls()
