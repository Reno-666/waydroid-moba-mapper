"""Direct Waydroid Android InputFlinger Multi-Touch backend (/dev/input/wl_touch_events).

Bypasses host compositor wl_touch quirks, Waydroid issue #1161 / #1097, X11/Weston
single-touch mouse fallback, multi-monitor scaling offsets, and window focus issues by
writing atomic 24-byte Linux `struct input_event` packets directly to Waydroid's
`/dev/input/wl_touch_events` FIFO — using the exact same protocol as Waydroid's own
hwcomposer (`wayland-hwc.cpp`).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from typing import BinaryIO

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

# 64-bit Linux `struct input_event`: struct timeval (tv_sec: int64, tv_usec: int64) + u16 type + u16 code + s32 value = 24 bytes
INPUT_EVENT_STRUCT = struct.Struct("<qqHHi")

# Pure POSIX / Android mksh bridge script (zero reliance on awk/sed which may be absent on toybox).
_BRIDGE_SHELL_SCRIPT = r"""
W=$(getprop waydroid.display_width 2>/dev/null | tr -d '\r\n' || true)
H=$(getprop waydroid.display_height 2>/dev/null | tr -d '\r\n' || true)
if [ -z "$W" ] || [ "$W" = "0" ] || [ -z "$H" ] || [ "$H" = "0" ]; then
    SZ=$(wm size 2>/dev/null | tail -n 1 || true)
    SZ=${SZ##*: }
    case "$SZ" in
        *x*)
            W=${SZ%%x*}
            H=${SZ#*x}
            H=${H%%[^0-9]*}
            if [ -n "$W" ] && [ -n "$H" ]; then
                setprop waydroid.display_width "$W" 2>/dev/null || true
                setprop waydroid.display_height "$H" 2>/dev/null || true
            fi
            ;;
    esac
fi
if [ -z "$W" ] || [ "$W" = "0" ]; then W=1920; fi
if [ -z "$H" ] || [ "$H" = "0" ]; then H=1080; fi

FIFO=/dev/input/wl_touch_events
if [ ! -p "$FIFO" ]; then
    rm -f "$FIFO" 2>/dev/null || true
    mkfifo "$FIFO" || exit 1
    chmod 0666 "$FIFO" || true
    chown 1000:1000 "$FIFO" 2>/dev/null || true
    sleep 0.35
fi

echo "WAYPAD_READY $W $H"
exec cat > "$FIFO"
"""


def pack_input_events(events: list[tuple[int, int, int]], timestamp_s: float | None = None) -> bytes:
    """Pack a batch of (ev_type, code, value) tuples into a single atomic Linux input_event buffer."""
    now = time.monotonic() if timestamp_s is None else timestamp_s
    sec = int(now)
    usec = int((now - sec) * 1_000_000)
    return b"".join(INPUT_EVENT_STRUCT.pack(sec, usec, etype, code, val) for etype, code, val in events)


def build_waydroid_down_packet(slot: int, tracking_id: int, px: int, py: int, timestamp_s: float | None = None) -> bytes:
    """Build the 6-event (144-byte) MT-B touch-down packet expected by Waydroid EventHub."""
    return pack_input_events(
        [
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_TRACKING_ID, tracking_id),
            (EV_ABS, ABS_MT_POSITION_X, px),
            (EV_ABS, ABS_MT_POSITION_Y, py),
            (EV_ABS, ABS_MT_PRESSURE, 50),
            (EV_SYN, SYN_REPORT, 0),
        ],
        timestamp_s=timestamp_s,
    )


def build_waydroid_move_packet(slot: int, tracking_id: int, px: int, py: int, timestamp_s: float | None = None) -> bytes:
    """Build the 6-event (144-byte) MT-B touch-motion packet matching Waydroid wayland-hwc.cpp."""
    return pack_input_events(
        [
            (EV_ABS, ABS_MT_SLOT, slot),
            (EV_ABS, ABS_MT_TRACKING_ID, tracking_id),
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
    """Injects native 10-finger MT-B touches directly into Waydroid's `/dev/input/wl_touch_events`."""

    def __init__(
        self,
        viewport: ViewportConfig | None = None,
        sink: BinaryIO | None = None,
        display_width: int | None = None,
        display_height: int | None = None,
    ) -> None:
        vp = viewport or ViewportConfig()
        w = display_width or vp.width or 1920
        h = display_height or vp.height or 1080
        super().__init__(vp, abs_max_x=max(1, w), abs_max_y=max(1, h))
        self._proc: subprocess.Popen[bytes] | None = None
        self._sink: BinaryIO | None = sink
        self.display_width: int = w
        self.display_height: int = h

        if self._sink is None:
            self._start_bridge()

    def _norm_to_coords(self, nx: float, ny: float) -> tuple[int, int]:
        nx_c = max(0.0, min(1.0, nx))
        ny_c = max(0.0, min(1.0, ny))
        return (
            int(round(nx_c * max(1, self.display_width))),
            int(round(ny_c * max(1, self.display_height))),
        )

    def _build_launch_candidates(self) -> list[list[str]]:
        waydroid_bin = shutil.which("waydroid")
        if not waydroid_bin:
            raise RuntimeError(
                "Không tìm thấy lệnh 'waydroid'. Hãy kiểm tra Waydroid đã được cài đặt hoặc chuyển sang backend 'uinput'."
            )
        shell_cmd = [waydroid_bin, "shell", "--", "/system/bin/sh", "-c", _BRIDGE_SHELL_SCRIPT]
        if os.geteuid() == 0:
            return [shell_cmd]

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
                return [["sudo", "-n"] + shell_cmd]

        candidates: list[list[str]] = []
        if has_gui and has_pkexec:
            candidates.append(["pkexec"] + shell_cmd)
            if has_sudo and has_tty:
                candidates.append(["sudo"] + shell_cmd)
        elif has_sudo:
            candidates.append(["sudo"] + shell_cmd)
        else:
            candidates.append(shell_cmd)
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
        # Skip any harmless pre-startup output lines until WAYPAD_READY or EOF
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
        return "", err or "Bridge exited before WAYPAD_READY"

    def _start_bridge(self) -> None:
        candidates = self._build_launch_candidates()
        log.info("Starting Waydroid direct touch bridge...")
        ready_line = ""
        last_err = ""

        for idx, cmd in enumerate(candidates):
            ready_line, last_err = self._try_launch(cmd)
            if ready_line:
                break
            # Only fall back from pkexec -> sudo when polkit agent is unavailable (not user cancel)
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
                "Không thể kết nối Waydroid Direct (/dev/input/wl_touch_events). "
                "Đảm bảo Waydroid đang chạy (waydroid show-full-ui).\n"
                f"Chi tiết: {last_err}"
            )

        m = re.match(r"WAYPAD_READY\s+(\d+)\s+(\d+)", ready_line)
        if m:
            w, h = int(m.group(1)), int(m.group(2))
            if w > 0 and h > 0:
                self.display_width = w
                self.display_height = h
                self._abs_max_x = w
                self._abs_max_y = h
                log.info("Waydroid Direct connected — Android display %dx%d", w, h)

        assert self._proc is not None and self._proc.stdin is not None
        self._sink = self._proc.stdin

    def _write_packet(self, payload: bytes) -> None:
        if self._sink is None:
            return
        try:
            self._sink.write(payload)
            self._sink.flush()
        except (BrokenPipeError, OSError) as exc:
            log.error("Waydroid Direct pipe write failed: %s", exc)
            self._sink = None

    def _emit_down(self, pt: TouchPoint, first_finger: bool, is_primary: bool) -> None:
        self._write_packet(build_waydroid_down_packet(pt.slot, pt.tracking_id, pt.ux, pt.uy))

    def _emit_move(self, pt: TouchPoint, is_primary: bool) -> None:
        self._write_packet(build_waydroid_move_packet(pt.slot, pt.tracking_id, pt.ux, pt.uy))

    def _emit_up(self, slot: int, last_finger: bool) -> None:
        self._write_packet(build_waydroid_up_packet(slot))

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self._sink is not None and self._proc is not None:
                try:
                    self._sink.close()
                except OSError:
                    pass
                self._sink = None
            if self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=1.5)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None
