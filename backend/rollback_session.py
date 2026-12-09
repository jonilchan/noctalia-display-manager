"""Bind delayed rollback to the compositor and endpoints which accepted a preview."""
import os
from pathlib import Path
import socket
import stat
import struct

from .process import available_timeout, check_deadline


def endpoint_paths(backend):
    """Every endpoint used for output writes (including wlroots/Wayland)."""
    kind = backend.id
    if kind == "niri":
        paths = [backend.session_key]
        if display := os.environ.get("WAYLAND_DISPLAY"):
            paths.append(Path(os.environ["XDG_RUNTIME_DIR"]) / display)
    elif kind == "hyprland":
        paths = [Path(backend.session_key) / ".socket.sock"]
    elif kind in ("sway", "scroll"):
        paths = [backend.socket_path]
    elif kind == "umbriel":
        paths = [backend.session_key, Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]]
    elif kind == "mango":
        paths = [backend.socket, backend.ipc_socket]
    elif kind in ("labwc", "dwl"):
        paths = [backend.socket]
    else:
        raise ValueError(f"No rollback endpoint defined for {kind}")
    result = [os.fspath(path) for path in paths]
    if not all(Path(path).is_absolute() for path in result):
        raise ValueError("Rollback requires absolute compositor socket paths")
    return result


def socket_signature(path):
    info = Path(path).stat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError(f"Not a socket owned by the current user: {path}")
    return [info.st_dev, info.st_ino]


def endpoint_identity(path, expected=None):
    signature = socket_signature(path)
    if expected is not None and signature != expected[:2]:
        raise ValueError(f"Compositor socket was replaced: {path}")
    # A process start tick disambiguates a recycled PID, and peer credentials
    # also protect against recycled socket inodes.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(available_timeout(1))
        client.connect(path)
        size = struct.calcsize("3i")
        pid, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))
    if uid != os.getuid() or pid <= 0:
        raise ValueError(f"Unexpected compositor socket owner: {path}")
    # Process names can contain spaces or parentheses. Fields after the last
    # ')' begin with field 3 (state); starttime is field 22.
    check_deadline()
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    if len(fields) <= 19 or socket_signature(path) != signature:
        raise ValueError(f"Compositor socket changed during lookup: {path}")
    identity = [*signature, pid, int(fields[19])]
    if expected is not None and identity != expected:
        raise ValueError(f"Compositor process was replaced: {path}")
    return identity


def capture_endpoints(backend):
    return {path: endpoint_identity(path) for path in endpoint_paths(backend)}


def verify_endpoints(endpoints):
    if not endpoints:
        raise ValueError("Rollback has no saved compositor endpoints")
    for path, expected in endpoints.items():
        endpoint_identity(path, expected)
