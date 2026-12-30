"""Tests for zero-dependency Wayland zwlr_layer_shell_v1 click-through HUD overlay."""

from __future__ import annotations

import array
import os
import select
import socket
import struct
import threading

import pytest
from PyQt6.QtWidgets import QApplication

from waypad.config import create_default_lien_quan_profile
from waypad.engine import EngineSnapshot
from waypad.gui.wayland_hud import (
    ANCHOR_ALL,
    WL_BUFFER_EV_RELEASE,
    WL_CALLBACK_EV_DONE,
    WL_DISPLAY_GET_REGISTRY,
    WL_DISPLAY_ID,
    WL_DISPLAY_SYNC,
    WL_REGISTRY_EV_GLOBAL,
    WL_SHM_CREATE_POOL,
    WL_SURFACE_ATTACH,
    WL_SURFACE_COMMIT,
    WL_SURFACE_SET_INPUT_REGION,
    ZWLR_LAYER_OVERLAY,
    ZWLR_LAYER_SHELL_GET_LAYER_SURFACE,
    ZWLR_LAYER_SURFACE_ACK_CONFIGURE,
    ZWLR_LAYER_SURFACE_EV_CONFIGURE,
    ZWLR_LAYER_SURFACE_SET_ANCHOR,
    ZWLR_LAYER_SURFACE_SET_EXCLUSIVE_ZONE,
    ZWLR_LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY,
    WaylandLayerHud,
    WaylandLayerShellUnsupported,
    _pack_str,
)


def _send_ev(sock: socket.socket, obj_id: int, opcode: int, payload: bytes = b"") -> None:
    msg = struct.pack("<II", obj_id, ((8 + len(payload)) << 16) | opcode) + payload
    sock.sendall(msg)


def _fake_compositor(
    server_sock: socket.socket,
    advertise_layer_shell: bool,
    recorded: list[tuple[int, int, bytes]],
    received_fds: list[int],
    stop_ev: threading.Event,
) -> None:
    buf = bytearray()
    registry_id = 0
    layer_shell_id = 0
    layer_surface_id = 0
    surface_id = 0
    shm_id = 0
    configured = False
    attached_buffers: list[int] = []

    try:
        while not stop_ev.is_set():
            r, _, _ = select.select([server_sock], [], [], 0.05)
            if not r:
                continue
            data, ancdata, _flags, _addr = server_sock.recvmsg(16384, socket.CMSG_SPACE(16))
            if not data:
                break
            for cmsg_level, cmsg_type, cmsg_data in ancdata:
                if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
                    fds = array.array("i")
                    fds.frombytes(cmsg_data[: len(cmsg_data) - (len(cmsg_data) % fds.itemsize)])
                    received_fds.extend(fds)
            buf.extend(data)

            while len(buf) >= 8:
                obj_id, size_op = struct.unpack_from("<II", buf, 0)
                msg_size = size_op >> 16
                opcode = size_op & 0xFFFF
                if len(buf) < msg_size:
                    break
                payload = bytes(buf[8:msg_size])
                del buf[:msg_size]
                recorded.append((obj_id, opcode, payload))

                if obj_id == WL_DISPLAY_ID and opcode == WL_DISPLAY_GET_REGISTRY:
                    (registry_id,) = struct.unpack_from("<I", payload, 0)
                    _send_ev(server_sock, registry_id, WL_REGISTRY_EV_GLOBAL, struct.pack("<I", 1) + _pack_str("wl_compositor") + struct.pack("<I", 4))
                    _send_ev(server_sock, registry_id, WL_REGISTRY_EV_GLOBAL, struct.pack("<I", 2) + _pack_str("wl_shm") + struct.pack("<I", 1))
                    if advertise_layer_shell:
                        _send_ev(server_sock, registry_id, WL_REGISTRY_EV_GLOBAL, struct.pack("<I", 3) + _pack_str("zwlr_layer_shell_v1") + struct.pack("<I", 4))
                elif obj_id == WL_DISPLAY_ID and opcode == WL_DISPLAY_SYNC:
                    (cb_id,) = struct.unpack_from("<I", payload, 0)
                    _send_ev(server_sock, cb_id, WL_CALLBACK_EV_DONE, struct.pack("<I", 0))
                elif obj_id == registry_id and opcode == 0:
                    name, = struct.unpack_from("<I", payload, 0)
                    # new_id is the final u32 of bind(name, iface_str, ver, new_id)
                    (new_id,) = struct.unpack_from("<I", payload, len(payload) - 4)
                    if name == 2:
                        shm_id = new_id
                    elif name == 3:
                        layer_shell_id = new_id
                elif obj_id == layer_shell_id and opcode == ZWLR_LAYER_SHELL_GET_LAYER_SURFACE:
                    layer_surface_id, surface_id = struct.unpack_from("<II", payload, 0)
                elif obj_id == surface_id and opcode == WL_SURFACE_COMMIT:
                    if not configured and layer_surface_id:
                        configured = True
                        _send_ev(server_sock, layer_surface_id, ZWLR_LAYER_SURFACE_EV_CONFIGURE, struct.pack("<III", 42, 640, 360))
                    elif attached_buffers:
                        # Release committed buffer immediately so double-buffering cycles cleanly
                        bid = attached_buffers.pop(0)
                        _send_ev(server_sock, bid, WL_BUFFER_EV_RELEASE)
                elif obj_id == surface_id and opcode == WL_SURFACE_ATTACH:
                    (bid,) = struct.unpack_from("<I", payload, 0)
                    attached_buffers.append(bid)
    finally:
        server_sock.close()


def test_wayland_layer_hud_handshake_clickthrough_and_shm_render() -> None:
    _app = QApplication.instance() or QApplication([])
    client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    recorded: list[tuple[int, int, bytes]] = []
    received_fds: list[int] = []
    stop_ev = threading.Event()
    server = threading.Thread(
        target=_fake_compositor,
        args=(server_sock, True, recorded, received_fds, stop_ev),
        daemon=True,
    )
    server.start()

    try:
        profile = create_default_lien_quan_profile()
        hud = WaylandLayerHud(profile, sock=client_sock)
        try:
            assert (hud.width, hud.height) == (640, 360)
            # Trigger a second frame with pressed L1 + aim ray
            snap = EngineSnapshot(
                lx=0.8,
                ly=-0.2,
                pressed_buttons={"L1"},
                active_skill_button="L1",
                aim_origin=(0.76, 0.82),
                aim_target=(0.85, 0.72),
            )
            hud.update_snapshot(snap)
            # Calling again with identical snapshot must be a no-op (0 extra commits)
            commits_before = sum(1 for o, op, _ in recorded if o == hud._surface_id and op == WL_SURFACE_COMMIT)
            hud.update_snapshot(snap)
            commits_after = sum(1 for o, op, _ in recorded if o == hud._surface_id and op == WL_SURFACE_COMMIT)
            assert commits_after == commits_before

            # Verify empty input region (click-through), OVERLAY layer, anchor all, exclusive_zone=-1, kb=0
            assert any(o == hud._surface_id and op == WL_SURFACE_SET_INPUT_REGION for o, op, _ in recorded)
            assert any(
                o == hud._layer_shell_id
                and op == ZWLR_LAYER_SHELL_GET_LAYER_SURFACE
                and struct.unpack_from("<I", pl, 12)[0] == ZWLR_LAYER_OVERLAY
                for o, op, pl in recorded
            )
            assert any(
                o == hud._layer_surface_id
                and op == ZWLR_LAYER_SURFACE_SET_ANCHOR
                and struct.unpack_from("<I", pl, 0)[0] == ANCHOR_ALL
                for o, op, pl in recorded
            )
            assert any(
                o == hud._layer_surface_id
                and op == ZWLR_LAYER_SURFACE_SET_EXCLUSIVE_ZONE
                and struct.unpack_from("<i", pl, 0)[0] == -1
                for o, op, pl in recorded
            )
            assert any(
                o == hud._layer_surface_id
                and op == ZWLR_LAYER_SURFACE_SET_KEYBOARD_INTERACTIVITY
                and struct.unpack_from("<I", pl, 0)[0] == 0
                for o, op, pl in recorded
            )
            assert any(
                o == hud._layer_surface_id
                and op == ZWLR_LAYER_SURFACE_ACK_CONFIGURE
                and struct.unpack_from("<I", pl, 0)[0] == 42
                for o, op, pl in recorded
            )
            assert any(o == hud._shm_id and op == WL_SHM_CREATE_POOL for o, op, _ in recorded)
            assert len(received_fds) == 1

            # Verify actual non-transparent ARGB pixels were drawn into the SHM buffer!
            assert hud._shm_map is not None
            first_frame = bytes(hud._shm_map[: hud._buffer_bytes])
            assert any(b != 0 for b in first_frame)
        finally:
            hud.close()
    finally:
        stop_ev.set()
        server.join(timeout=1.0)
        for fd in received_fds:
            os.close(fd)


def test_wayland_layer_hud_raises_unsupported_when_global_missing() -> None:
    _app = QApplication.instance() or QApplication([])
    client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    recorded: list[tuple[int, int, bytes]] = []
    received_fds: list[int] = []
    stop_ev = threading.Event()
    server = threading.Thread(
        target=_fake_compositor,
        args=(server_sock, False, recorded, received_fds, stop_ev),
        daemon=True,
    )
    server.start()
    try:
        profile = create_default_lien_quan_profile()
        with pytest.raises(WaylandLayerShellUnsupported):
            WaylandLayerHud(profile, sock=client_sock)
    finally:
        stop_ev.set()
        server.join(timeout=1.0)
