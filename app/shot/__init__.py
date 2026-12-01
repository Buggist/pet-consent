"""Screenshot module for the desktop pet.

Kept separate from the consent state machine on purpose: a bug in the capture
overlay must never be able to wedge the authorisation gate.
"""

from .capture import DesktopCapture, grab_desktop, logical_rect_from_physical
from .controller import ShotController

__all__ = ["DesktopCapture", "ShotController", "grab_desktop", "logical_rect_from_physical"]
