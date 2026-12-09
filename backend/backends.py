"""Select an adapter for the current compositor session."""
import os

from .hyprland import instance_path
from .hyprland_adapter import HyprlandBackend
from .interface import DisplayBackend, OutputReader
from .niri import NiriBackend
from .umbriel import UmbrielBackend, session_socket


def select_backend() -> DisplayBackend | OutputReader:
    if path := session_socket():
        return UmbrielBackend(path)
    if instance := instance_path():
        return HyprlandBackend(instance)
    if socket := os.environ.get("NIRI_SOCKET"):
        return NiriBackend(socket)
    raise ValueError("Run Noctalia in a supported Niri, Hyprland or Umbriel session")
