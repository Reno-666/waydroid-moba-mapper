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
