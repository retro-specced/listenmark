"""Colours for text."""

from gi.repository import Gdk


def rgba(red: float, green: float, blue: float, alpha: float = 1.0) -> Gdk.RGBA:
    # Older PyGObject ignores numbers passed to Gdk.RGBA() itself.
    color = Gdk.RGBA()
    color.red, color.green, color.blue, color.alpha = red, green, blue, alpha
    return color
