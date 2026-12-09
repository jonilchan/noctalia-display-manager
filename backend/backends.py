"""Select an adapter for the current compositor session."""
import os

from .hyprland import instance_path
from .hyprland_adapter import HyprlandBackend
from .interface import DisplayBackend
from .niri import NiriBackend


def select_backend() -> DisplayBackend:
    if instance := instance_path():
        return HyprlandBackend(instance)
    if socket := os.environ.get("NIRI_SOCKET"):
        return NiriBackend(socket)
    raise ValueError("Run Noctalia in a supported Niri or Hyprland session")
