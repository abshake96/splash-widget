"""splash-widget: menu-bar prefill/decode tok/s for the Splash inference engine."""

from importlib import metadata as _metadata

try:
    __version__ = _metadata.version("splash-widget")
except _metadata.PackageNotFoundError:  # not installed (e.g. running from a raw checkout)
    __version__ = "0.1.0"
