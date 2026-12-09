"""Select an adapter for the current compositor session."""
import os

from .dwl import DwlBackend, DwlReader, dwl_session
from .hyprland import instance_path
from .hyprland_adapter import HyprlandBackend
from .interface import DisplayBackend, OutputReader
from .kde import KdeReader, kde_session
from .labwc import LabwcBackend, LabwcReader, labwc_session
from .mango import MangoBackend, MangoReader, mango_session
from .niri import NiriBackend
from .scroll import ScrollBackend, scroll_socket
from .sway import SwayBackend, sway_socket
from .umbriel import UmbrielBackend, session_socket
from .umbriel_write import UmbrielWritableBackend, writable_session


def select_backend() -> DisplayBackend | OutputReader:
    if socket := kde_session():
        return KdeReader(socket)
    if socket := dwl_session():
        backend = DwlBackend if os.environ.get("NOCTALIA_DWL_EDIT") == "1" else DwlReader
        return backend(socket, "local")
    if path := session_socket():
        return UmbrielWritableBackend(path) if writable_session(path) else UmbrielBackend(path)
    if instance := instance_path():
        return HyprlandBackend(instance)
    if socket := scroll_socket():
        return ScrollBackend(socket)
    if socket := sway_socket():
        return SwayBackend(socket)
    if session := mango_session():
        if session[1] and os.environ.get("NOCTALIA_MANGO_EDIT") == "1":
            return MangoBackend(*session)
        return MangoReader(*session)
    if session := labwc_session():
        return LabwcBackend(*session) if os.environ.get("NOCTALIA_LABWC_EDIT") == "1" else LabwcReader(*session)
    if socket := os.environ.get("NIRI_SOCKET"):
        return NiriBackend(socket)
    raise ValueError("Run Noctalia in a supported Niri, Hyprland, Umbriel, Sway, Scroll, Labwc, Mango, dwl or KDE Wayland session")
