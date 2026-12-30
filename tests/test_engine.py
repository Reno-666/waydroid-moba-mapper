"""Comprehensive tests for MobaMapperEngine: LS joystick, L1/L2/R1/R2 + RS skill aim, cancel slide, combos."""

from __future__ import annotations

import math

from waypad.config import ButtonMapping, create_default_lien_quan_profile
from waypad.engine import MobaMapperEngine, apply_radial_deadzone
from waypad.gamepad import GamepadEvent
from waypad.simulator import run_simulation
from waypad.uinput_touch import MockTouchDevice


def test_radial_deadzone_scaling() -> None:
    assert apply_radial_deadzone(0.05, 0.05, 0.15) == (0.0, 0.0, 0.0)
    ux, uy, mag = apply_radial_deadzone(1.0, 0.0, 0.2)
    assert abs(ux - 1.0) < 1e-6 and abs(uy) < 1e-6 and abs(mag - 1.0) < 1e-6
    # Diagonal vector (1, 1) is clamped to unit circle magnitude 1.0
    ux2, uy2, mag2 = apply_radial_deadzone(1.0, 1.0, 0.2)
    assert abs(math.hypot(ux2, uy2) - 1.0) < 1e-6


def test_skill_aim_press_rotate_rs_and_release_casts() -> None:
    profile = create_default_lien_quan_profile()
    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    l1 = profile.get_mapping("L1")
    assert l1 is not None

    # Pre-tilt RS to the right, then press L1:
    # Engine must touch DOWN at L1 center first, then drag outward after aim_start_delay_ms!
    engine.handle_event(GamepadEvent(kind="right_stick", x=1.0, y=0.0))
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))

    assert len(touch.events) == 1
    down = touch.events[0]
    assert down.kind == "down" and down.tag == "L1"
    assert abs(down.nx - l1.x) < 1e-4 and abs(down.ny - l1.y) < 1e-4

    # Advance past aim_start_delay_ms (12ms) -> finger drags right!
    t[0] += 0.020
    engine.tick(t[0])
    moves = [ev for ev in touch.events if ev.kind == "move"]
    assert len(moves) >= 1
    assert moves[-1].nx > l1.x + 0.05

    # Rotate RS upward -> finger moves up above skill center
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=-1.0))
    assert touch.events[-1].kind == "move"
    assert touch.events[-1].ny < l1.y - 0.10

    # Release L1 -> finger lifts to cast skill!
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=False))
    assert touch.events[-1].kind == "up"
    assert len(touch.active_points()) == 0
    assert touch.btn_touch_state == 0


def test_skill_cancel_slides_to_cancel_zone_and_ignores_release() -> None:
    profile = create_default_lien_quan_profile()
    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    # Hold R2 and aim left
    engine.handle_event(GamepadEvent(kind="button", button="R2", pressed=True))
    t[0] += 0.020
    engine.tick(t[0])
    engine.handle_event(GamepadEvent(kind="right_stick", x=-0.9, y=0.0))

    # Press B (Cancel)
    engine.handle_event(GamepadEvent(kind="button", button="B", pressed=True))
    for _ in range(8):
        t[0] += 0.012
        engine.tick(t[0])

    # Verify the last move before UP reached Cancel Zone
    up_idx = next(i for i in range(len(touch.events) - 1, -1, -1) if touch.events[i].kind == "up")
    last_move = touch.events[up_idx - 1]
    assert last_move.kind == "move"
    assert abs(last_move.nx - profile.cancel_zone.x) < 1e-3
    assert abs(last_move.ny - profile.cancel_zone.y) < 1e-3
    assert len(touch.active_points()) == 0

    # Releasing R2 afterward must NOT emit any extra touch events
    count_before = len(touch.events)
    engine.handle_event(GamepadEvent(kind="button", button="R2", pressed=False))
    assert len(touch.events) == count_before


def test_simultaneous_move_aim_and_flash_combo() -> None:
    profile = create_default_lien_quan_profile()
    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    # Move with LS + hold R1 + hold L2 (Flash) + tap A simultaneously
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.8, y=-0.4))
    t[0] += 0.015
    engine.tick(t[0])
    engine.handle_event(GamepadEvent(kind="button", button="R1", pressed=True))
    engine.handle_event(GamepadEvent(kind="button", button="L2", pressed=True))
    engine.handle_event(GamepadEvent(kind="button", button="A", pressed=True))

    active = touch.active_points()
    assert len(active) == 4
    assert 0 in active  # LS always on slot 0

    # Clean release of all
    engine.release_all()
    assert len(touch.active_points()) == 0
    assert touch.btn_touch_state == 0


def test_camera_pan_yields_to_skill_aim() -> None:
    profile = create_default_lien_quan_profile()
    profile.camera_pan.enabled = True
    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    # Pan camera with RS while no skill is held
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.9, y=0.0))
    assert any(pt.tag == "CAM" for pt in touch.active_points().values())

    # Pressing L1 must immediately release camera pan and take RS control
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))
    assert not any(pt.tag == "CAM" for pt in touch.active_points().values())
    assert any(pt.tag == "L1" for pt in touch.active_points().values())


def test_turbo_tap_oscillates() -> None:
    profile = create_default_lien_quan_profile()
    profile.set_mapping(ButtonMapping("A", "Đánh nhanh", "turbo_tap", x=0.9, y=0.82, turbo_hz=10.0))
    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    engine.handle_event(GamepadEvent(kind="button", button="A", pressed=True))
    for _ in range(10):
        t[0] += 0.055
        engine.tick(t[0])
    engine.handle_event(GamepadEvent(kind="button", button="A", pressed=False))

    downs = [ev for ev in touch.events if ev.kind == "down"]
    ups = [ev for ev in touch.events if ev.kind == "up"]
    assert len(downs) >= 4
    assert len(downs) == len(ups)
    assert touch.btn_touch_state == 0


def test_end_to_end_simulator() -> None:
    profile = create_default_lien_quan_profile()
    stats = run_simulation(profile, verbose=False)
    assert stats["downs"] >= 6
    assert stats["downs"] == stats["ups"]
    assert stats["moves"] >= 8
    assert stats["max_concurrent_simulated"] == 4
    assert stats["remaining_active"] == 0
    assert stats["final_btn_touch"] == 0


def test_keep_last_aim_holds_direction_when_rs_relaxes() -> None:
    profile = create_default_lien_quan_profile()
    l1 = profile.get_mapping("L1")
    assert l1 is not None
    l1.keep_last_aim = True

    touch = MockTouchDevice(profile.viewport)
    t = [0.0]
    engine = MobaMapperEngine(profile, touch, clock=lambda: t[0])

    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))
    t[0] += 0.020
    engine.tick(t[0])
    engine.handle_event(GamepadEvent(kind="right_stick", x=1.0, y=0.0))
    aimed_x = next(iter(touch.active_points().values())).nx
    assert aimed_x > l1.x + 0.05

    # Relax RS back to deadzone while L1 is still held -> aim must NOT snap back to center!
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=0.0))
    still_x = next(iter(touch.active_points().values())).nx
    assert abs(still_x - aimed_x) < 1e-6
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=False))
    assert len(touch.active_points()) == 0


def test_get_snapshot_never_blocks_gui_when_engine_lock_held() -> None:
    import threading
    import time

    profile = create_default_lien_quan_profile()
    touch = MockTouchDevice(profile.viewport)
    engine = MobaMapperEngine(profile, touch)
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))
    initial = engine.get_snapshot()
    assert "L1" in initial.pressed_buttons

    acquired = threading.Event()
    release = threading.Event()

    def _hold_lock() -> None:
        with engine._lock:
            acquired.set()
            release.wait(timeout=1.0)

    th = threading.Thread(target=_hold_lock, daemon=True)
    th.start()
    assert acquired.wait(timeout=1.0)
    try:
        t0 = time.monotonic()
        snap = engine.get_snapshot()
        elapsed = time.monotonic() - t0
        assert elapsed < 0.1, f"get_snapshot blocked for {elapsed:.3f}s!"
        assert "L1" in snap.pressed_buttons
    finally:
        release.set()
        th.join(timeout=1.0)


