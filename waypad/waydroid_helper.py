#!/usr/bin/env python3
"""Minimal root helper: ensures & opens Waydroid's /dev/input/wl_touch_events FIFO with O_NONBLOCK.

Why this handles desktop PCs with NO physical touchscreen:
- Waydroid's `wayland-hwc.cpp` only sets `waydroid.display_width`/`height` and creates
  `/dev/input/wl_touch_events` when `wl_seat` advertises `WL_SEAT_CAPABILITY_TOUCH`.
- On desktop PCs without a touchscreen, `/dev/input/wl_touch_events` doesn't exist yet even
  while Waydroid is running! Android's `EventHub` watches `/dev/input` via `inotify`, so:
  1. We locate the running Waydroid container PID (`/proc/<pid>/root/dev/input`).
  2. We read (and if missing/0, set via `setprop`) `waydroid.display_width` & `height` FIRST
     so `EventHub::getAbsoluteAxisInfo` configures valid `0..W` x `0..H` touch axes.
  3. We create `/proc/<pid>/root/dev/input/wl_touch_events` atomically with `umask(0)` + `0666`
     + `chown(1000, 1000)` (avoiding any `IN_CREATE` vs `chmod` permission race).
  4. We wait up to 3s for `EventHub` to open the read end (`os.open(..., O_WRONLY|O_NONBLOCK)`
     stops returning `ENXIO`) BEFORE printing `WAYPAD_READY`!
"""

from __future__ import annotations

import errno
import os
import re
import signal
import stat
import struct
import subprocess
import sys
import time

DEV_INPUT_REL = "dev/input"
FIFO_NAME = "wl_touch_events"
LXC_PATH = "/var/lib/waydroid/lxc"
HDR_STRUCT = struct.Struct("<H")
MAX_FRAME_BYTES = 4096  # POSIX PIPE_BUF atomic write limit


def find_waydroid_container() -> tuple[int, str] | None:
    """Locate the running Waydroid container PID and its `/proc/<pid>/root/dev/input/wl_touch_events` path."""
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

    # Prefer a PID that already has wl_touch_events, else any PID with Waydroid's /dev/input dir
    fallback_match: tuple[int, str] | None = None
    for pid in candidate_pids:
        dev_input = f"/proc/{pid}/root/{DEV_INPUT_REL}"
        fifo_path = f"{dev_input}/{FIFO_NAME}"
        try:
            if not os.path.isdir(dev_input):
                continue
            if os.path.exists(fifo_path) and stat.S_ISFIFO(os.stat(fifo_path).st_mode):
                return pid, fifo_path
            if fallback_match is None:
                # Confirm it's Waydroid's /dev/input (usually contains wl_pointer_events or wl_keyboard_events)
                fallback_match = (pid, fifo_path)
        except OSError:
            continue
    return fallback_match


def _run_lxc(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        res = subprocess.run(
            ["lxc-attach", "-P", LXC_PATH, "-n", "waydroid", "--", *cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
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


def _detect_wm_size() -> tuple[int, int] | None:
    """Read Android's actual display resolution using native `cmd window size` (no Java env needed)."""
    out = _run_lxc(["/system/bin/cmd", "window", "size"], timeout=2.0)
    if not out:
        return None
    matches = re.findall(r"(\d+)x(\d+)", out)
    if matches:
        w, h = int(matches[-1][0]), int(matches[-1][1])
        if w > 0 and h > 0:
            return w, h
    return None


def ensure_display_props(fallback_w: int, fallback_h: int) -> tuple[int, int, bool]:
    """Ensure `waydroid.display_width` and `height` are set so EventHub registers valid touch axes.

    Returns `(width, height, was_updated)`.
    """
    w_txt = _run_lxc(["/system/bin/getprop", "waydroid.display_width"]) or _read_prop_cli("waydroid.display_width")
    h_txt = _run_lxc(["/system/bin/getprop", "waydroid.display_height"]) or _read_prop_cli("waydroid.display_height")
    if w_txt.isdigit() and h_txt.isdigit():
        w, h = int(w_txt), int(h_txt)
        if w > 0 and h > 0:
            return w, h, False

    detected = _detect_wm_size()
    w, h = detected if detected else (max(1, fallback_w), max(1, fallback_h))
    _run_lxc(["/system/bin/setprop", "waydroid.display_width", str(w)])
    _run_lxc(["/system/bin/setprop", "waydroid.display_height", str(h)])
    return w, h, True


def create_fifo_atomically(fifo_path: str) -> None:
    """Create a 0666 FIFO owned by Android system (1000:1000) without umask/IN_CREATE race."""
    if os.path.lexists(fifo_path):
        try:
            os.unlink(fifo_path)
            time.sleep(0.06)  # Give EventHub inotify a moment to process IN_DELETE
        except OSError:
            pass
    old_umask = os.umask(0)
    try:
        os.mkfifo(fifo_path, 0o666)
    finally:
        os.umask(old_umask)
    try:
        os.chown(fifo_path, 1000, 1000)
    except OSError:
        pass


def open_fifo_nonblock(path: str) -> int:
    return os.open(path, os.O_WRONLY | os.O_NONBLOCK)


def ensure_and_open_fifo(
    fifo_path: str,
    create_if_missing: bool = True,
    recreate: bool = False,
    wait_timeout: float = 3.0,
) -> int:
    """Ensure the FIFO exists and open it with O_WRONLY|O_NONBLOCK once EventHub attaches."""
    exists_as_fifo = os.path.exists(fifo_path) and stat.S_ISFIFO(os.stat(fifo_path).st_mode)

    if recreate or (create_if_missing and not exists_as_fifo):
        create_fifo_atomically(fifo_path)
    elif exists_as_fifo:
        try:
            return open_fifo_nonblock(fifo_path)
        except OSError as exc:
            if exc.errno != errno.ENXIO or not create_if_missing:
                raise
            # Stale FIFO with no EventHub reader -> recreate once to trigger EventHub inotify
            create_fifo_atomically(fifo_path)

    deadline = time.monotonic() + max(0.0, wait_timeout)
    last_exc: OSError | None = None
    while True:
        try:
            return open_fifo_nonblock(fifo_path)
        except OSError as exc:
            last_exc = exc
            if exc.errno != errno.ENXIO or time.monotonic() >= deadline:
                raise last_exc
            time.sleep(0.05)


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
                    # Waydroid display hotplug may recreate wl_touch_events; reopen once.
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
    create_override = False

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
        elif args[i] == "--create-fifo":
            create_override = True
            i += 1
        else:
            i += 1

    if override_fifo:
        pid = os.getpid()
        fifo_path = override_fifo
        w, h = max(1, fallback_w), max(1, fallback_h)
        props_updated = False
        create_if_missing = create_override
        wait_timeout = 2.0 if create_override else 0.0
    else:
        found = find_waydroid_container()
        if found is None:
            sys.stderr.write(
                "Không tìm thấy container Waydroid đang chạy (không thấy tiến trình surfaceflinger).\n"
                "Hãy mở Waydroid trước (waydroid show-full-ui) rồi bấm Bắt đầu lại.\n"
            )
            sys.stderr.flush()
            return 1
        pid, fifo_path = found
        w, h, props_updated = ensure_display_props(fallback_w, fallback_h)
        create_if_missing = True
        wait_timeout = 3.0

    try:
        fifo_fd = ensure_and_open_fifo(
            fifo_path,
            create_if_missing=create_if_missing,
            recreate=props_updated,
            wait_timeout=wait_timeout,
        )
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

    # Only signal WAYPAD_READY AFTER EventHub has opened the FIFO and O_NONBLOCK open succeeded!
    sys.stdout.write(f"WAYPAD_READY {w} {h} {pid}\n")
    sys.stdout.flush()

    return relay_frames(sys.stdin.fileno(), fifo_path, fifo_fd)


if __name__ == "__main__":
    raise SystemExit(main())
