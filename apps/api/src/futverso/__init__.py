"""Futverso backend API package."""

from importlib.metadata import PackageNotFoundError, version

DISTRIBUTION_NAME = "futverso-api"

try:
    __version__ = version(DISTRIBUTION_NAME)
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0"

__all__ = ["DISTRIBUTION_NAME", "__version__"]
