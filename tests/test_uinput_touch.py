"""Tests for Multi-Touch Protocol B slot manager and BTN_TOUCH lifecycle."""

from __future__ import annotations

from waypad.config import ViewportConfig
from waypad.uinput_touch import MockTouchDevice


def test_btn_touch_lifecycle_multi_finger() -> None:
    touch = MockTouchDevice(ViewportConfig(1920, 1080, 0, 0, 1920, 1080))
    assert touch.btn_touch_state == 0

    # Finger 1 down -> BTN_TOUCH becomes 1
    touch.touch_down(0, 0.2, 0.8, tag="LS")
    assert touch.btn_touch_state == 1
    assert touch.events[-1].btn_touch == 1

    # Finger 2 down -> BTN_TOUCH stays 1 (no redundant change)
    touch.touch_down(1, 0.8, 0.7, tag="L1")
    assert touch.btn_touch_state == 1
    assert touch.events[-1].btn_touch is None
    assert len(touch.active_points()) == 2

    # Finger 1 up -> Finger 2 still touching, so BTN_TOUCH MUST stay 1!
    touch.touch_up(0)
    assert touch.btn_touch_state == 1
    assert touch.events[-1].btn_touch is None
    assert len(touch.active_points()) == 1

    # Finger 2 up -> Last finger lifted, BTN_TOUCH MUST become 0!
    touch.touch_up(1)
    assert touch.btn_touch_state == 0
    assert touch.events[-1].btn_touch == 0
    assert len(touch.active_points()) == 0


def test_slot_allocation_skips_reserved_joystick_slot() -> None:
    touch = MockTouchDevice()
    s1 = touch.allocate_slot({0})
    assert s1 == 1
    touch.touch_down(s1, 0.5, 0.5)
    s2 = touch.allocate_slot({0})
    assert s2 == 2
    touch.touch_down(s2, 0.6, 0.6)
    touch.touch_up(s1)
    # Round-robin picks slot 3 next instead of immediately colliding on just-released slot 1
    s3 = touch.allocate_slot({0})
    assert s3 == 3
    assert s3 != 0
    touch.release_all()
    assert touch.btn_touch_state == 0
    assert len(touch.active_points()) == 0
