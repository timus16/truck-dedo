"""Truck Dede shared library: settings, models, db, tracking, observability."""

__version__ = "0.1.0"

from truckde_shared.config import Settings, get_settings

__all__ = ["Settings", "__version__", "get_settings"]
