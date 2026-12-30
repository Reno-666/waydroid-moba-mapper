"""Zero-dependency native Wayland Layer-Shell (zwlr_layer_shell_v1) click-through HUD overlay.

Why native `zwlr_layer_shell_v1` instead of a regular Qt xdg-shell window on Wayland?
- On KDE Plasma 6 (KWin Wayland), Hyprland, Sway, Wayfire, and River, regular Qt windows
  cannot float above fullscreen Waydroid games (`WindowStaysOnTopHint` is ignored on xdg-shell).
- `zwlr_layer_shell_v1` with `LAYER_OVERLAY (3)`, `exclusive_zone = -1`, `keyboard_interactivity = 0`,
  and an empty `wl_region` input region stays permanently visible ABOVE fullscreen Waydroid,
  passes 100% of mouse/touch input straight through, and never steals focus — using only Python
  stdlib (`socket`, `struct`, `mmap`, `os.memfd_create`) + PyQt6's `QImage`/`QPainter`.
"""

from __future__ import annotations

import array
import logging
import mmap
import os
import select
import socket
import struct
import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QImage, QPainter

from waypad.config import Profile
from waypad.engine import EngineSnapshot
from waypad.gui.canvas import paint_play_hud

log = logging.getLogger(__name__)

# Core Wayland opcodes (verified against wayland.xml)
WL_DISPLAY_ID = 1
WL_DISPLAY_SYNC = 0
WL_DISPLAY_GET_REGISTRY = 1
WL_DISPLAY_EV_ERROR = 0
WL_DISPLAY_EV_DELETE_ID = 1

WL_REGISTRY_BIND = 0
WL_REGISTRY_EV_GLOBAL = 0

WL_CALLBACK_EV_DONE = 0

WL_COMPOSITOR_CREATE_SURFACE = 0
WL_COMPOSITOR_CREATE_REGION = 1

WL_SHM_CREATE_POOL = 0
WL_SHM_FORMAT_ARGB8888 = 0

WL_SHM_POOL_CREATE_BUFFER = 0
WL_SHM_POOL_DESTROY = 1

WL_BUFFER_DESTROY = 0
WL_BUFFER_EV_RELEASE = 0

WL_SURFACE_DESTROY = 0
WL_SURFACE_ATTACH = 1
WL_SURFACE_DAMAGE = 2
WL_SURFACE_SET_INPUT_REGION = 5
WL_SURFACE_COMMIT = 6

WL_REGION_DESTROY = 0

# zwlr_layer_shell_v1 opcodes (verified against swaywm/wlr-protocols)
ZWLR_LAYER_SHELL_GET_LAYER_SURFACE = 0
ZWLR_LAYER_OVERLAY = 3

ZWLR_LAYER_SURFACE_SET_SIZE = 0
ZWLR_LAYER_SURFACE_SET_ANCHOR = 1
ZWLR_LAYER_SURFACE_SET_EXCLUSIVE_ZONE = 2
ZWLR_LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY = 4
ZWLR_LAYER_SURFACE_ACK_CONFIGURE = 6
ZWLR_LAYER_SURFACE_DESTROY = 7
ZWLR_LAYER_SURFACE_EV_CONFIGURE = 0
ZWLR_LAYER_SURFACE_EV_CLOSED = 1

ANCHOR_ALL = 1 | 2 | 4 | 8  # TOP | BOTTOM | LEFT | RIGHT


class WaylandLayerShellUnsupported(RuntimeError):
    """Raised when not running on a Wayland compositor that supports zwlr_layer_shell_v1."""


def _pack_str(text: str) -> bytes:
    raw = text.encode("utf-8") + b"\x00"
    pad = (-len(raw)) % 4
    return struct.pack("<I", len(raw)) + raw + (b"\x00" * pad)


def _unpack_str(payload: bytes, offset: int) -> tuple[str, int]:
    (length,) = struct.unpack_from("<I", payload, offset)
    offset += 4
    raw = payload[offset : offset + max(0, length - 1)]
    padded = (length + 3) & ~3
    return raw.decode("utf-8", errors="replace"), offset + padded


def _wayland_socket_path() -> str | None:
    disp = os.environ.get("WAYLAND_DISPLAY", "")
    if not disp:
        return None
    if disp.startswith("/"):
        return disp if os.path.exists(disp) else None
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "")
    if not runtime_dir:
        return None
    path = os.path.join(runtime_dir, disp)
    return path if os.path.exists(path) else None


class WaylandLayerHud:
    """Click-through always-on-top button HUD rendered via Wayland zwlr_layer_shell_v1."""

    def __init__(
        self,
        profile: Profile,
        sock: socket.socket | None = None,
    ) -> None:
        self.profile = profile
        self._profile_rev = 0
        self._sock: socket.socket | None = None
        self._next_id = 2
        self._rx_buf = bytearray()
        self._globals: dict[str, tuple[int, int]] = {}
        self._pending_callbacks: set[int] = set()
        self._callbacks_done: set[int] = set()

        self._compositor_id = 0
        self._shm_id = 0
        self._layer_shell_id = 0
        self._surface_id = 0
        self._layer_surface_id = 0

        self._pool_id = 0
        self._shm_fd: int | None = None
        self._shm_map: mmap.mmap | None = None
        self._buffer_ids: list[int] = []
        self._buffer_busy: list[bool] = [False, False]
        self._buffer_stride = 0
        self._buffer_bytes = 0

        self.width = 0
        self.height = 0
        self.closed = False
        self._last_state_key: tuple | None = None
        self._qimage: QImage | None = None

        try:
            self._connect_and_setup(sock=sock)
        except Exception:
            self.close()
            raise

    def _alloc_id(self) -> int:
        oid = self._next_id
        self._next_id += 1
        return oid

    def _send(self, obj_id: int, opcode: int, payload: bytes = b"", fds: list[int] | None = None) -> None:
        if self._sock is None or self.closed:
            return
        size = 8 + len(payload)
        msg = struct.pack("<II", obj_id, (size << 16) | opcode) + payload
        if fds:
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds))]
            self._sock.sendmsg([msg], anc)
        else:
            self._sock.sendall(msg)

    def _pump_events(self, timeout: float = 0.0) -> None:
        if self._sock is None or self.closed:
            return
        while True:
            r, _, _ = select.select([self._sock], [], [], timeout)
            timeout = 0.0
            if not r:
                break
            try:
                data = self._sock.recv(16384)
            except BlockingIOError:
                break
            except OSError:
                self.closed = True
                break
            if not data:
                self.closed = True
                break
            self._rx_buf.extend(data)

        while len(self._rx_buf) >= 8:
            obj_id, size_op = struct.unpack_from("<II", self._rx_buf, 0)
            msg_size = size_op >> 16
            opcode = size_op & 0xFFFF
            if msg_size < 8:
                self.closed = True
                break
            if len(self._rx_buf) < msg_size:
                break
            payload = bytes(self._rx_buf[8:msg_size])
            del self._rx_buf[:msg_size]
            self._handle_event(obj_id, opcode, payload)

    def _handle_event(self, obj_id: int, opcode: int, payload: bytes) -> None:
        if obj_id == WL_DISPLAY_ID:
            if opcode == WL_DISPLAY_EV_ERROR and len(payload) >= 12:
                err_obj, err_code = struct.unpack_from("<II", payload, 0)
                err_msg, _ = _unpack_str(payload, 8)
                log.error("Wayland protocol error on obj=%d code=%d: %s", err_obj, err_code, err_msg)
                self.closed = True
            return

        if obj_id == self._registry_id and opcode == WL_REGISTRY_EV_GLOBAL and len(payload) >= 12:
            (name,) = struct.unpack_from("<I", payload, 0)
            iface, off = _unpack_str(payload, 4)
            (ver,) = struct.unpack_from("<I", payload, off)
            self._globals[iface] = (name, ver)
            return

        if opcode == WL_CALLBACK_EV_DONE and obj_id in self._pending_callbacks:
            self._pending_callbacks.discard(obj_id)
            self._callbacks_done.add(obj_id)
            return

        if obj_id == self._layer_surface_id:
            if opcode == ZWLR_LAYER_SURFACE_EV_CONFIGURE and len(payload) >= 12:
                serial, w, h = struct.unpack_from("<III", payload, 0)
                self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_ACK_CONFIGURE, struct.pack("<I", serial))
                new_w = w or self.profile.viewport.width or 1920
                new_h = h or self.profile.viewport.height or 1080
                if new_w != self.width or new_h != self.height:
                    self._reallocate_buffers(new_w, new_h)
                    self._last_state_key = None  # Force repaint at new size
            elif opcode == ZWLR_LAYER_SURFACE_EV_CLOSED:
                self.closed = True
            return

        if opcode == WL_BUFFER_EV_RELEASE and obj_id in self._buffer_ids:
            idx = self._buffer_ids.index(obj_id)
            self._buffer_busy[idx] = False

    def _roundtrip(self, timeout: float = 0.6) -> None:
        cb_id = self._alloc_id()
        self._pending_callbacks.add(cb_id)
        self._send(WL_DISPLAY_ID, WL_DISPLAY_SYNC, struct.pack("<I", cb_id))
        deadline = time.monotonic() + timeout
        while cb_id not in self._callbacks_done and not self.closed and time.monotonic() < deadline:
            self._pump_events(timeout=0.05)

    def _connect_and_setup(self, sock: socket.socket | None = None) -> None:
        if sock is not None:
            self._sock = sock
        else:
            path = _wayland_socket_path()
            if not path:
                raise WaylandLayerShellUnsupported("Không có phiên Wayland (WAYLAND_DISPLAY chưa được đặt).")
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(1.0)
            s.connect(path)
            self._sock = s

        self._registry_id = self._alloc_id()
        self._send(WL_DISPLAY_ID, WL_DISPLAY_GET_REGISTRY, struct.pack("<I", self._registry_id))
        self._roundtrip(timeout=0.6)

        for required in ("wl_compositor", "wl_shm", "zwlr_layer_shell_v1"):
            if required not in self._globals:
                raise WaylandLayerShellUnsupported(f"Compositor không hỗ trợ '{required}'.")

        comp_name, comp_ver = self._globals["wl_compositor"]
        shm_name, _ = self._globals["wl_shm"]
        shell_name, shell_ver = self._globals["zwlr_layer_shell_v1"]

        self._compositor_id = self._alloc_id()
        self._send(
            self._registry_id,
            WL_REGISTRY_BIND,
            struct.pack("<I", comp_name) + _pack_str("wl_compositor") + struct.pack("<II", min(comp_ver, 4), self._compositor_id),
        )

        self._shm_id = self._alloc_id()
        self._send(
            self._registry_id,
            WL_REGISTRY_BIND,
            struct.pack("<I", shm_name) + _pack_str("wl_shm") + struct.pack("<II", 1, self._shm_id),
        )

        self._layer_shell_id = self._alloc_id()
        self._send(
            self._registry_id,
            WL_REGISTRY_BIND,
            struct.pack("<I", shell_name)
            + _pack_str("zwlr_layer_shell_v1")
            + struct.pack("<II", min(shell_ver, 4), self._layer_shell_id),
        )

        # Create surface + EMPTY input region (100% click-through on Wayland!)
        self._surface_id = self._alloc_id()
        self._send(self._compositor_id, WL_COMPOSITOR_CREATE_SURFACE, struct.pack("<I", self._surface_id))

        empty_region_id = self._alloc_id()
        self._send(self._compositor_id, WL_COMPOSITOR_CREATE_REGION, struct.pack("<I", empty_region_id))
        self._send(self._surface_id, WL_SURFACE_SET_INPUT_REGION, struct.pack("<I", empty_region_id))
        self._send(empty_region_id, WL_REGION_DESTROY)

        # Attach layer surface on OVERLAY layer spanning full screen without stealing focus
        self._layer_surface_id = self._alloc_id()
        self._send(
            self._layer_shell_id,
            ZWLR_LAYER_SHELL_GET_LAYER_SURFACE,
            struct.pack("<IIII", self._layer_surface_id, self._surface_id, 0, ZWLR_LAYER_OVERLAY)
            + _pack_str("waypad-hud"),
        )
        self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_SET_SIZE, struct.pack("<II", 0, 0))
        self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_SET_ANCHOR, struct.pack("<I", ANCHOR_ALL))
        self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_SET_EXCLUSIVE_ZONE, struct.pack("<i", -1))
        self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY, struct.pack("<I", 0))
        self._send(self._surface_id, WL_SURFACE_COMMIT)

        # Wait briefly for compositor configure(serial, width, height)
        deadline = time.monotonic() + 0.8
        while self.width == 0 and not self.closed and time.monotonic() < deadline:
            self._pump_events(timeout=0.05)

        if self.closed or self.width == 0:
            raise WaylandLayerShellUnsupported("Compositor không gửi sự kiện configure cho layer surface.")

        # Render initial static HUD immediately so buttons appear right away
        self.update_snapshot(EngineSnapshot(), force=True)
        log.info("Wayland Layer-Shell HUD active (%dx%d, OVERLAY click-through)", self.width, self.height)

    def _destroy_buffers(self) -> None:
        for bid in self._buffer_ids:
            try:
                self._send(bid, WL_BUFFER_DESTROY)
            except OSError:
                pass
        self._buffer_ids.clear()
        self._buffer_busy = [False, False]
        if self._pool_id:
            try:
                self._send(self._pool_id, WL_SHM_POOL_DESTROY)
            except OSError:
                pass
            self._pool_id = 0
        if self._shm_map is not None:
            try:
                self._shm_map.close()
            except OSError:
                pass
            self._shm_map = None
        if self._shm_fd is not None:
            try:
                os.close(self._shm_fd)
            except OSError:
                pass
            self._shm_fd = None

    def _reallocate_buffers(self, width: int, height: int) -> None:
        self._destroy_buffers()
        self.width = max(1, width)
        self.height = max(1, height)
        self._buffer_stride = self.width * 4
        self._buffer_bytes = self._buffer_stride * self.height
        total_bytes = self._buffer_bytes * 2

        fd = os.memfd_create("waypad-hud", os.MFD_CLOEXEC)
        os.ftruncate(fd, total_bytes)
        mm = mmap.mmap(fd, total_bytes, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)

        pool_id = self._alloc_id()
        self._send(self._shm_id, WL_SHM_CREATE_POOL, struct.pack("<Ii", pool_id, total_bytes), fds=[fd])

        b0 = self._alloc_id()
        b1 = self._alloc_id()
        self._send(
            pool_id,
            WL_SHM_POOL_CREATE_BUFFER,
            struct.pack("<IiiiiI", b0, 0, self.width, self.height, self._buffer_stride, WL_SHM_FORMAT_ARGB8888),
        )
        self._send(
            pool_id,
            WL_SHM_POOL_CREATE_BUFFER,
            struct.pack(
                "<IiiiiI",
                b1,
                self._buffer_bytes,
                self.width,
                self.height,
                self._buffer_stride,
                WL_SHM_FORMAT_ARGB8888,
            ),
        )

        self._shm_fd = fd
        self._shm_map = mm
        self._pool_id = pool_id
        self._buffer_ids = [b0, b1]
        self._buffer_busy = [False, False]
        self._qimage = QImage(self.width, self.height, QImage.Format.Format_ARGB32_Premultiplied)

    def set_profile(self, profile: Profile) -> None:
        self.profile = profile
        self._profile_rev += 1
        self._last_state_key = None

    def mark_dirty(self) -> None:
        self._profile_rev += 1
        self._last_state_key = None

    def update_snapshot(self, snapshot: EngineSnapshot, force: bool = False) -> None:
        """Pump Wayland events non-blocking and repaint HUD only when visual state changed."""
        if self.closed:
            return
        self._pump_events(timeout=0.0)
        if self.closed or self._shm_map is None or self._qimage is None or not self._buffer_ids:
            return

        state_key = (
            self._profile_rev,
            round(self.profile.gamepad.overlay_opacity, 2),
            frozenset(snapshot.pressed_buttons),
            snapshot.active_skill_button,
            round(snapshot.lx, 2),
            round(snapshot.ly, 2),
            None if snapshot.aim_origin is None else (round(snapshot.aim_origin[0], 3), round(snapshot.aim_origin[1], 3)),
            None if snapshot.aim_target is None else (round(snapshot.aim_target[0], 3), round(snapshot.aim_target[1], 3)),
        )
        if not force and state_key == self._last_state_key:
            return

        slot = 0 if not self._buffer_busy[0] else (1 if not self._buffer_busy[1] else -1)
        if slot < 0:
            return  # Both compositor buffers still in flight; skip frame cleanly

        self._qimage.fill(Qt.GlobalColor.transparent)
        painter = QPainter(self._qimage)
        paint_play_hud(
            painter,
            QRectF(0.0, 0.0, float(self.width), float(self.height)),
            self.profile,
            snapshot,
            opacity=self.profile.gamepad.overlay_opacity,
        )
        painter.end()

        ptr = self._qimage.constBits()
        if ptr is None:
            return
        raw = ptr.asstring(self._buffer_bytes)
        offset = slot * self._buffer_bytes
        self._shm_map[offset : offset + self._buffer_bytes] = raw

        try:
            self._send(self._surface_id, WL_SURFACE_ATTACH, struct.pack("<Iii", self._buffer_ids[slot], 0, 0))
            self._send(self._surface_id, WL_SURFACE_DAMAGE, struct.pack("<iiii", 0, 0, self.width, self.height))
            self._send(self._surface_id, WL_SURFACE_COMMIT)
            self._buffer_busy[slot] = True
            self._last_state_key = state_key
        except OSError:
            self.closed = True

    def close(self) -> None:
        if self.closed and self._sock is None:
            return
        try:
            self._destroy_buffers()
            if self._layer_surface_id and self._sock is not None:
                try:
                    self._send(self._layer_surface_id, ZWLR_LAYER_SURFACE_DESTROY)
                except OSError:
                    pass
            if self._surface_id and self._sock is not None:
                try:
                    self._send(self._surface_id, WL_SURFACE_DESTROY)
                except OSError:
                    pass
        finally:
            self.closed = True
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
