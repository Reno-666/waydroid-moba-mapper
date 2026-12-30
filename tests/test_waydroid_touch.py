"""Tests for WaydroidDirectTouchDevice (/dev/input/wl_touch_events 24-byte MT-B packets)."""

from __future__ import annotations

import io
import struct

from waypad.config import ViewportConfig, create_default_lien_quan_profile
from waypad.engine import MobaMapperEngine
from waypad.gamepad import GamepadEvent
from waypad.waydroid_touch import (
    ABS_MT_POSITION_X,
    ABS_MT_POSITION_Y,
    ABS_MT_PRESSURE,
    ABS_MT_SLOT,
    ABS_MT_TRACKING_ID,
    EV_ABS,
    EV_SYN,
    INPUT_EVENT_STRUCT,
    SYN_REPORT,
    WaydroidDirectTouchDevice,
)


def _unpack_events(raw: bytes) -> list[tuple[int, int, int]]:
    assert len(raw) % INPUT_EVENT_STRUCT.size == 0
    out: list[tuple[int, int, int]] = []
    for i in range(0, len(raw), INPUT_EVENT_STRUCT.size):
        _sec, _usec, etype, code, val = INPUT_EVENT_STRUCT.unpack_from(raw, i)
        out.append((etype, code, val))
    return out


def test_waydroid_direct_multitouch_move_plus_skill_aim_never_interrupts_movement() -> None:
    buf = io.BytesIO()
    profile = create_default_lien_quan_profile()
    dev = WaydroidDirectTouchDevice(
        viewport=ViewportConfig(1920, 1080, 0, 0, 1920, 1080),
        sink=buf,
        display_width=1920,
        display_height=1080,
    )
    t = [0.0]
    engine = MobaMapperEngine(profile, dev, clock=lambda: t[0])

    # 1. Start moving with LS (slot 0)
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.9, y=0.0))
    t[0] += 0.015
    engine.tick(t[0])
    assert 0 in dev.active_points()

    # 2. Press & hold L1 while continuing to move LS -> slot 0 MUST stay down!
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))
    t[0] += 0.020
    engine.tick(t[0])
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.8, y=-0.4))
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=-1.0))

    active = dev.active_points()
    assert len(active) == 2
    assert 0 in active  # Movement still active
    skill_slot = next(s for s in active if s != 0)

    # Check raw binary packets written to Waydroid FIFO: NO slot 0 UP (-1) and NO skill UP (-1) yet!
    events = _unpack_events(buf.getvalue())
    up_events = [ev for ev in events if ev == (EV_ABS, ABS_MT_TRACKING_ID, -1)]
    assert len(up_events) == 0

    # Verify proper MT-B structure: includes SLOT, TRACKING_ID, X, Y, PRESSURE=50, SYN_REPORT
    assert (EV_ABS, ABS_MT_PRESSURE, 50) in events
    assert (EV_SYN, SYN_REPORT, 0) in events
    assert (EV_ABS, ABS_MT_SLOT, 0) in events
    assert (EV_ABS, ABS_MT_SLOT, skill_slot) in events

    # 3. Release L1 -> ONLY skill_slot lifts (-1), slot 0 (movement) STILL active!
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=False))
    assert list(dev.active_points().keys()) == [0]

    events_after = _unpack_events(buf.getvalue())
    # Last 3 events must be: SLOT=skill_slot, TRACKING_ID=-1, SYN_REPORT=0
    assert events_after[-3:] == [
        (EV_ABS, ABS_MT_SLOT, skill_slot),
        (EV_ABS, ABS_MT_TRACKING_ID, -1),
        (EV_SYN, SYN_REPORT, 0),
    ]

    # 4. Stop moving -> slot 0 lifts cleanly
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.0, y=0.0))
    assert len(dev.active_points()) == 0
    dev.close()


def test_waydroid_direct_square_viewport_maps_directly_without_desktop_offset() -> None:
    buf = io.BytesIO()
    vp = ViewportConfig(desktop_width=3840, desktop_height=1080, offset_x=1920, offset_y=0, width=1000, height=1000)
    dev = WaydroidDirectTouchDevice(viewport=vp, sink=buf, display_width=1000, display_height=1000)
    pt = dev.touch_down(0, 0.5, 0.25, tag="TEST")
    assert (pt.ux, pt.uy) == (500, 250)
    events = _unpack_events(buf.getvalue())
    assert (EV_ABS, ABS_MT_POSITION_X, 500) in events
    assert (EV_ABS, ABS_MT_POSITION_Y, 250) in events
    dev.close()


def test_helper_fails_fast_with_enxio_when_fifo_has_no_reader(tmp_path) -> None:
    import os
    import time
    import pytest

    fifo = tmp_path / "wl_touch_events"
    os.mkfifo(fifo)

    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="ENXIO"):
        WaydroidDirectTouchDevice(fifo_path=str(fifo), display_width=1920, display_height=1080)
    assert time.monotonic() - t0 < 2.0


def test_helper_streams_real_multitouch_over_posix_fifo(tmp_path) -> None:
    import os
    import select
    import time

    fifo = tmp_path / "wl_touch_events"
    os.mkfifo(fifo)
    # Simulate Android EventHub holding the read end open non-blocking
    reader_fd = os.open(str(fifo), os.O_RDONLY | os.O_NONBLOCK)
    try:
        dev = WaydroidDirectTouchDevice(fifo_path=str(fifo), display_width=1920, display_height=1080)
        try:
            dev.touch_down(0, 0.2, 0.8, tag="LS")
            dev.touch_down(1, 0.8, 0.7, tag="L1")
            dev.touch_move(1, 0.9, 0.6)
            dev.touch_up(1)
            dev.touch_up(0)

            received = bytearray()
            expected_bytes = (6 + 6 + 6 + 3 + 3) * INPUT_EVENT_STRUCT.size
            deadline = time.monotonic() + 2.0
            while len(received) < expected_bytes and time.monotonic() < deadline:
                r, _, _ = select.select([reader_fd], [], [], 0.05)
                if r:
                    try:
                        chunk = os.read(reader_fd, 4096)
                        if chunk:
                            received.extend(chunk)
                    except BlockingIOError:
                        pass

            assert len(received) == expected_bytes
            evs = _unpack_events(bytes(received))
            # Verify wayland-hwc.cpp exact tracking_id == slot for both fingers
            assert (EV_ABS, ABS_MT_SLOT, 0) in evs
            assert (EV_ABS, ABS_MT_TRACKING_ID, 0) in evs
            assert (EV_ABS, ABS_MT_SLOT, 1) in evs
            assert (EV_ABS, ABS_MT_TRACKING_ID, 1) in evs
            assert evs.count((EV_ABS, ABS_MT_TRACKING_ID, -1)) == 2
        finally:
            dev.close()
    finally:
        os.close(reader_fd)


def test_nonblocking_write_never_freezes_when_fifo_stalls(tmp_path) -> None:
    import os
    import time

    fifo = tmp_path / "wl_touch_events"
    os.mkfifo(fifo)
    # Open read end, then intentionally NEVER read from it so FIFO + pipe buffers fill completely
    reader_fd = os.open(str(fifo), os.O_RDONLY | os.O_NONBLOCK)
    try:
        dev = WaydroidDirectTouchDevice(fifo_path=str(fifo), display_width=1920, display_height=1080)
        try:
            dev.touch_down(0, 0.2, 0.8, tag="LS")
            t0 = time.monotonic()
            # Blast 1,500 moves (~219 KB >> 64 KB pipe buffer) -> MUST return fast and never deadlock!
            for i in range(1500):
                dev.touch_move(0, 0.2 + (i % 50) * 0.005, 0.8)
            elapsed = time.monotonic() - t0
            assert elapsed < 1.5, f"Non-blocking write stalled for {elapsed:.2f}s!"
        finally:
            dev.close()
    finally:
        os.close(reader_fd)


def test_helper_creates_missing_fifo_and_waits_for_eventhub_reader(tmp_path) -> None:
    """Simulates a desktop PC with no physical touchscreen: wl_touch_events does not exist yet,
    waydroid_helper creates it atomically (0666), and connects as soon as EventHub's inotify opens it."""
    import os
    import stat
    import subprocess
    import sys
    import threading
    import time
    from waypad.waydroid_touch import HELPER_SCRIPT

    fifo = tmp_path / "wl_touch_events"
    assert not fifo.exists()

    opened_reader: list[int] = []

    def _simulate_eventhub_inotify() -> None:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if fifo.exists() and stat.S_ISFIFO(os.stat(fifo).st_mode):
                opened_reader.append(os.open(str(fifo), os.O_RDONLY | os.O_NONBLOCK))
                return
            time.sleep(0.02)

    th = threading.Thread(target=_simulate_eventhub_inotify, daemon=True)
    th.start()

    proc = subprocess.Popen(
        [sys.executable, str(HELPER_SCRIPT), "--fifo", str(fifo), "--create-fifo", "--fallback-width", "1920", "--fallback-height", "1080"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    try:
        assert proc.stdout is not None
        ready = proc.stdout.readline().decode("utf-8", errors="replace").strip()
        assert ready.startswith("WAYPAD_READY 1920 1080")
        assert (os.stat(fifo).st_mode & 0o777) == 0o666
    finally:
        proc.terminate()
        proc.wait(timeout=2.0)
        th.join(timeout=1.0)
        for fd in opened_reader:
            os.close(fd)


