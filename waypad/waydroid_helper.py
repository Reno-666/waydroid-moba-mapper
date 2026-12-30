#!/usr/bin/env python3
"""Minimal root helper: opens Waydroid's /dev/input/wl_touch_events FIFO with O_NONBLOCK.

Why a tiny standalone stdlib script instead of `waydroid shell ... exec cat > FIFO`?
- Works identically under `pkexec` (which strips PYTHONPATH/env) using only Python stdlib.
- Opens `/proc/<container_pid>/root/dev/input/wl_touch_events` directly with
  `os.O_WRONLY | os.O_NONBLOCK` BEFORE printing `WAYPAD_READY`:
  - Fails fast on ENOENT/ENXIO if Waydroid isn't showing a window or EventHub isn't reading.
  - Never blocks or deadlocks the parent app if EventHub lags (drops stale frames on EAGAIN).
- Writes each length-prefixed frame in a single atomic `os.write()` (< PIPE_BUF 4096 B) so
  hwcomposer writes can never interleave mid-packet, and transparently re-opens on hotplug EPIPE.
"""

from __future__ import annotations

import errno
import os
import signal
import stat
import struct
import subprocess
import sys

FIFO_REL = "dev/input/wl_touch_events"
LXC_PATH = "/var/lib/waydroid/lxc"
HDR_STRUCT = struct.Struct("<H")
MAX_FRAME_BYTES = 4096  # POSIX PIPE_BUF atomic write limit


def find_waydroid_fifo() -> tuple[int, str] | None:
    """Locate the Waydroid container PID whose /proc/<pid>/root/dev/input/wl_touch_events is a FIFO."""
    candidate_pids: list[int] = []

    # 1. Scan /proc for Android-only processes (surfaceflinger / system_server)
    preferred: list[int] = []
    secondary: list[int] = []
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/comm", "r", encoding="utf-8", errors="replace") as fh:
                    comm = fh.read().strip()
            except OSError:
                continue
            if comm == "surfaceflinger":
                preferred.append(int(entry))
            elif comm in ("system_server", "android.hardwar"):
                secondary.append(int(entry))
    except OSError:
        pass
    candidate_pids.extend(preferred)
    candidate_pids.extend(secondary)

    # 2. Fallback: ask lxc-info for the waydroid container init PID
    try:
        out = subprocess.run(
            ["lxc-info", "-P", LXC_PATH, "-n", "waydroid", "-pH"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        pid_txt = out.stdout.strip()
        if pid_txt.isdigit():
            pid_int = int(pid_txt)
            if pid_int not in candidate_pids:
                candidate_pids.append(pid_int)
    except Exception:
        pass

    for pid in candidate_pids:
        path = f"/proc/{pid}/root/{FIFO_REL}"
        try:
            st = os.stat(path)
            if stat.S_ISFIFO(st.st_mode):
                return pid, path
        except OSError:
            continue
    return None


def _read_prop_lxc(prop: str) -> str:
    try:
        res = subprocess.run(
            ["lxc-attach", "-P", LXC_PATH, "-n", "waydroid", "--", "/system/bin/getprop", prop],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def _read_prop_cli(prop: str) -> str:
    try:
        res = subprocess.run(
            ["waydroid", "prop", "get", prop],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def read_display_size(fallback_w: int, fallback_h: int) -> tuple[int, int]:
    """Query Android's waydroid.display_width & height without ever blocking long."""
    for reader in (_read_prop_lxc, _read_prop_cli):
        w_txt = reader("waydroid.display_width")
        h_txt = reader("waydroid.display_height")
        if w_txt.isdigit() and h_txt.isdigit():
            w, h = int(w_txt), int(h_txt)
            if w > 0 and h > 0:
                return w, h
    return max(1, fallback_w), max(1, fallback_h)


def open_fifo_nonblock(path: str) -> int:
    return os.open(path, os.O_WRONLY | os.O_NONBLOCK)


def relay_frames(in_fd: int, fifo_path: str, fifo_fd: int) -> int:
    """Read length-prefixed (<H) input_event frames from in_fd and write atomically to fifo_fd."""
    buf = bytearray()
    try:
        while True:
            try:
                chunk = os.read(in_fd, 4096)
            except InterruptedError:
                continue
            if not chunk:
                break
            buf.extend(chunk)

            while len(buf) >= 2:
                (frame_len,) = HDR_STRUCT.unpack_from(buf, 0)
                if frame_len == 0 or frame_len > MAX_FRAME_BYTES:
                    # Invalid framing; bail cleanly rather than corrupting EventHub
                    return 2
                if len(buf) < 2 + frame_len:
                    break
                frame = bytes(buf[2 : 2 + frame_len])
                del buf[: 2 + frame_len]

                try:
                    os.write(fifo_fd, frame)
                except BlockingIOError:
                    # EventHub queue temporarily full — drop stale frame, NEVER block!
                    continue
                except BrokenPipeError:
                    # Waydroid display hotplug may delete and recreate wl_touch_events; reopen once.
                    try:
                        os.close(fifo_fd)
                    except OSError:
                        pass
                    try:
                        fifo_fd = open_fifo_nonblock(fifo_path)
                        os.write(fifo_fd, frame)
                    except OSError:
                        return 0
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        continue
                    return 0
    finally:
        try:
            os.close(fifo_fd)
        except OSError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)

    fallback_w = 1920
    fallback_h = 1080
    override_fifo = ""

    i = 0
    while i < len(args):
        if args[i] == "--fallback-width" and i + 1 < len(args):
            fallback_w = int(args[i + 1])
            i += 2
        elif args[i] == "--fallback-height" and i + 1 < len(args):
            fallback_h = int(args[i + 1])
            i += 2
        elif args[i] == "--fifo" and i + 1 < len(args):
            override_fifo = args[i + 1]
            i += 2
        else:
            i += 1

    if override_fifo:
        pid = os.getpid()
        fifo_path = override_fifo
        w, h = max(1, fallback_w), max(1, fallback_h)
    else:
        found = find_waydroid_fifo()
        if found is None:
            sys.stderr.write(
                "Không tìm thấy /dev/input/wl_touch_events trong container Waydroid.\n"
                "Hãy mở màn hình Waydroid trước (waydroid show-full-ui) rồi bấm Bắt đầu lại.\n"
            )
            sys.stderr.flush()
            return 1
        pid, fifo_path = found
        w, h = read_display_size(fallback_w, fallback_h)

    try:
        fifo_fd = open_fifo_nonblock(fifo_path)
    except OSError as exc:
        if exc.errno == errno.ENXIO:
            sys.stderr.write(
                f"Android EventHub chưa mở pipe {fifo_path} (ENXIO).\n"
                "Hãy đảm bảo cửa sổ Waydroid đang mở hiển thị game rồi thử lại.\n"
            )
        elif exc.errno == errno.EACCES:
            sys.stderr.write(f"Không có quyền ghi vào {fifo_path} (cần quyền root/pkexec).\n")
        else:
            sys.stderr.write(f"Không mở được {fifo_path}: {exc}\n")
        sys.stderr.flush()
        return 1

    # Only signal WAYPAD_READY AFTER the non-blocking FIFO open succeeded!
    sys.stdout.write(f"WAYPAD_READY {w} {h} {pid}\n")
    sys.stdout.flush()

    return relay_frames(sys.stdin.fileno(), fifo_path, fifo_fd)


if __name__ == "__main__":
    raise SystemExit(main())
