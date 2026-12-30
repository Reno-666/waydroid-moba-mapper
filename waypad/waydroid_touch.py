"""Direct Waydroid Android InputFlinger Multi-Touch backend (/dev/input/wl_touch_events).

Spawns the minimal stdlib root helper (`waypad/waydroid_helper.py`) which opens
`/proc/<container_pid>/root/dev/input/wl_touch_events` directly with
`O_WRONLY | O_NONBLOCK`, then streams atomic 24-byte Linux `struct input_event`
frames matching Waydroid's `wayland-hwc.cpp` byte-for-byte — never blocking the
gamepad reader, engine ticker, or PyQt6 UI thread.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import BinaryIO, Callable

from waypad.config import ViewportConfig
from waypad.uinput_touch import BaseTouchBackend, TouchPoint

log = logging.getLogger(__name__)

# Linux evdev constants (avoid runtime evdev import requirement for packing)
EV_SYN = 0x00
EV_ABS = 0x03
SYN_REPORT = 0x00
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X = 0x35
ABS_MT_POSITION_Y = 0x36
ABS_MT_TRACKING_ID = 0x39
ABS_MT_PRESSURE = 0x3A

# Native Linux `struct input_event` (24 bytes on x86_64/aarch64: timeval(16) + u16 + u16 + s32)
INPUT_EVENT_STRUCT = struct.Struct("@llHHi")
FRAME_HEADER_STRUCT = struct.Struct("<H")
HELPER_SCRIPT = Path(__file__).resolve().with_name("waydroid_helper.py")


def pack_input_events(events: list[tuple[int, int, int]], timestamp_s: float | None = None) -> bytes:
    """Pack a batch of (ev_type, code, value) tuples into a single atomic Linux input_event buffer."""
    now = time.monotonic() if timestamp_s is None else timestamp_s
    sec = int(now)
    usec = int((now - sec) * 1_000_000)
    return b"".join(INPUT_EVENT_STRUCT.pack(sec, usec, etype, code, val) for etype, code, val in events)


def build_waydroid_down_packet(
    slot: int, tracking_id: int | None, px: int, py: int, timestamp_s: float | None = None
) -> bytes:
    """Build the 6-event (144-byte) MT-B touch-down packet matching Waydroid wayland-hwc.cpp."""
    tid = slot if tracking_id is None else tracking_id
    return pack_input_events(
        [
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_TRACKING_ID, tid),
            (EV_ABS, ABS_MT_POSITION_X, px),
            (EV_ABS, ABS_MT_POSITION_Y, py),
            (EV_ABS, ABS_MT_PRESSURE, 50),
            (EV_SYN, SYN_REPORT, 0),
        ],
        timestamp_s=timestamp_s,
    )


def build_waydroid_move_packet(
    slot: int, tracking_id: int | None, px: int, py: int, timestamp_s: float | None = None
) -> bytes:
    """Build the 6-event (144-byte) MT-B touch-motion packet matching Waydroid wayland-hwc.cpp."""
    tid = slot if tracking_id is None else tracking_id
    return pack_input_events(
        [
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_TRACKING_ID, tid),
            (EV_ABS, ABS_MT_POSITION_X, px),
            (EV_ABS, ABS_MT_POSITION_Y, py),
            (EV_ABS, ABS_MT_PRESSURE, 50),
            (EV_SYN, SYN_REPORT, 0),
        ],
        timestamp_s=timestamp_s,
    )


def build_waydroid_up_packet(slot: int, timestamp_s: float | None = None) -> bytes:
    """Build the 3-event (72-byte) MT-B touch-up packet matching Waydroid wayland-hwc.cpp."""
    return pack_input_events(
        [
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_TRACKING_ID, -1),
            (EV_SYN, SYN_REPORT, 0),
        ],
        timestamp_s=timestamp_s,
    )


def is_waydroid_available() -> bool:
    """Return True if the `waydroid` CLI is installed on this Linux host."""
    return shutil.which("waydroid") is not None


class WaydroidDirectTouchDevice(BaseTouchBackend):
    """Non-blocking direct 10-finger MT-B writer for Waydroid's `/dev/input/wl_touch_events`."""

    def __init__(
        self,
        viewport: ViewportConfig | None = None,
        sink: BinaryIO | None = None,
        display_width: int | None = None,
        display_height: int | None = None,
        fifo_path: str | None = None,
        on_disconnect: Callable[[str], None] | None = None,
    ) -> None:
        vp = viewport or ViewportConfig()
        w = display_width or vp.width or 1920
        h = display_height or vp.height or 1080
        super().__init__(vp, abs_max_x=max(1, w), abs_max_y=max(1, h))
        self._proc: subprocess.Popen[bytes] | None = None
        self._sink: BinaryIO | None = sink
        self._sink_fd: int | None = None
        self._on_disconnect = on_disconnect
        self._disconnect_notified = False
        self.display_width: int = w
        self.display_height: int = h
        self.container_pid: int | None = None
        self.dropped_frames: int = 0

        if self._sink is None:
            self._start_helper(fifo_path=fifo_path)

    def _norm_to_coords(self, nx: float, ny: float) -> tuple[int, int]:
        nx_c = max(0.0, min(1.0, nx))
        ny_c = max(0.0, min(1.0, ny))
        return (
            int(round(nx_c * max(1, self.display_width))),
            int(round(ny_c * max(1, self.display_height))),
        )

    def _build_launch_candidates(self, fifo_path: str | None = None) -> list[list[str]]:
        helper_cmd = [
            sys.executable,
            str(HELPER_SCRIPT),
            "--fallback-width",
            str(self.display_width),
            "--fallback-height",
            str(self.display_height),
        ]
        if fifo_path:
            # Test / explicit host FIFO path runs directly without privilege elevation
            return [helper_cmd + ["--fifo", fifo_path]]

        if os.geteuid() == 0:
            return [helper_cmd]

        has_sudo = shutil.which("sudo") is not None
        has_pkexec = shutil.which("pkexec") is not None
        has_gui = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        has_tty = sys.stdin.isatty()

        # Fast path: passwordless / cached sudo credentials
        if has_sudo:
            check = subprocess.run(
                ["sudo", "-n", "true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if check.returncode == 0:
                return [["sudo", "-n"] + helper_cmd]

        candidates: list[list[str]] = []
        if has_gui and has_pkexec:
            candidates.append(["pkexec"] + helper_cmd)
            if has_sudo and has_tty:
                candidates.append(["sudo"] + helper_cmd)
        elif has_sudo:
            candidates.append(["sudo"] + helper_cmd)
        else:
            candidates.append(helper_cmd)
        return candidates

    def _try_launch(self, cmd: list[str]) -> tuple[str, str]:
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        except OSError as exc:
            return "", str(exc)

        assert self._proc.stdout is not None and self._proc.stdin is not None
        ready_line = ""
        for _ in range(32):
            line_bytes = self._proc.stdout.readline()
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace").strip()
            if line.startswith("WAYPAD_READY"):
                ready_line = line
                break

        if ready_line:
            return ready_line, ""

        err = ""
        if self._proc.stderr is not None:
            try:
                err = self._proc.stderr.read().decode("utf-8", errors="replace").strip()
            except Exception:
                pass
        self.close()
        return "", err or "Helper kết thúc trước khi mở được /dev/input/wl_touch_events"

    def _start_helper(self, fifo_path: str | None = None) -> None:
        candidates = self._build_launch_candidates(fifo_path=fifo_path)
        log.info("Starting Waydroid direct non-blocking FIFO helper...")
        ready_line = ""
        last_err = ""

        for idx, cmd in enumerate(candidates):
            ready_line, last_err = self._try_launch(cmd)
            if ready_line:
                break
            if (
                cmd[0] == "pkexec"
                and idx + 1 < len(candidates)
                and any(
                    hint in last_err.lower()
                    for hint in ("no authentication agent", "could not connect", "not found")
                )
            ):
                log.warning("pkexec unavailable (%s), retrying with sudo...", last_err)
                continue
            break

        if not ready_line:
            raise RuntimeError(
                "Không thể kết nối Waydroid Direct (/dev/input/wl_touch_events).\n"
                f"Chi tiết: {last_err}"
            )

        m = re.match(r"WAYPAD_READY\s+(\d+)\s+(\d+)(?:\s+(\d+))?", ready_line)
        if m:
            w, h = int(m.group(1)), int(m.group(2))
            if w > 0 and h > 0:
                self.display_width = w
                self.display_height = h
                self._abs_max_x = w
                self._abs_max_y = h
            if m.group(3):
                self.container_pid = int(m.group(3))
            log.info(
                "Waydroid Direct connected — Android display %dx%d (pid=%s)",
                self.display_width,
                self.display_height,
                self.container_pid,
            )

        assert self._proc is not None and self._proc.stdin is not None
        self._sink_fd = self._proc.stdin.fileno()
        # CRITICAL: strictly non-blocking pipe write so a stalled helper can NEVER freeze the app!
        os.set_blocking(self._sink_fd, False)

    def _notify_disconnect(self, reason: str) -> None:
        if self._disconnect_notified:
            return
        self._disconnect_notified = True
        if self._on_disconnect is not None:
            self._on_disconnect(reason)

    def _write_packet(self, payload: bytes) -> None:
        # 1. Helper subprocess path: non-blocking atomic length-prefixed write (<< PIPE_BUF 4096 B)
        if self._sink_fd is not None:
            framed = FRAME_HEADER_STRUCT.pack(len(payload)) + payload
            try:
                os.write(self._sink_fd, framed)
            except BlockingIOError:
                self.dropped_frames += 1
            except BrokenPipeError:
                log.error("Waydroid Direct helper pipe closed (BrokenPipe)")
                self._sink_fd = None
                self._notify_disconnect("Mất kết nối cầu nối Waydroid Direct (Waydroid có thể đã đóng).")
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    self.dropped_frames += 1
                else:
                    log.error("Waydroid Direct write failed: %s", exc)
                    self._sink_fd = None
                    self._notify_disconnect(f"Lỗi ghi Waydroid Direct: {exc}")
            return

        # 2. Direct BinaryIO sink (used in unit tests)
        if self._sink is not None:
            try:
                self._sink.write(payload)
                self._sink.flush()
            except (BrokenPipeError, OSError) as exc:
                log.error("Waydroid Direct sink write failed: %s", exc)
                self._sink = None

    def _emit_down(self, pt: TouchPoint, first_finger: bool, is_primary: bool) -> None:
        # Match wayland-hwc.cpp identically: ABS_MT_TRACKING_ID = slot
        self._write_packet(build_waydroid_down_packet(pt.slot, pt.slot, pt.ux, pt.uy))

    def _emit_move(self, pt: TouchPoint, is_primary: bool) -> None:
        self._write_packet(build_waydroid_move_packet(pt.slot, pt.slot, pt.ux, pt.uy))

    def _emit_up(self, slot: int, last_finger: bool) -> None:
        self._write_packet(build_waydroid_up_packet(slot))

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._sink_fd = None
            if self._proc is not None:
                if self._proc.stdin is not None:
                    try:
                        self._proc.stdin.close()
                    except OSError:
                        pass
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=1.5)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None
