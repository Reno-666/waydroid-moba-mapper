"""Hardware-free MOBA combo simulator for testing profiles & verifying multi-touch output."""

from __future__ import annotations

import math

from waypad.config import Profile
from waypad.engine import MobaMapperEngine
from waypad.gamepad import GamepadEvent
from waypad.uinput_touch import MockTouchDevice


def run_simulation(profile: Profile, verbose: bool = True) -> dict[str, int]:
    """Run a realistic MOBA gameplay sequence through MobaMapperEngine + MockTouchDevice.

    Simulates:
    1. Moving diagonally with Left Analog Stick (Slot 0)
    2. Holding L1 (Chiêu 1) while rotating Right Analog Stick to aim, then releasing to cast
    3. Holding R2 (Chiêu cuối) while aiming AND canceling it with B (Hủy chiêu)
    4. Pro Flash-combo: moving + holding R1 (Chiêu 2) + aiming + tapping L2 (Phép bổ trợ)
    5. Pressing A (Đánh thường) and releasing all controls cleanly
    """
    sim_time = [0.0]

    def clock() -> float:
        return sim_time[0]

    touch = MockTouchDevice(profile.viewport, record=True)
    engine = MobaMapperEngine(profile, touch, clock=clock)

    def advance(ms: float) -> None:
        sim_time[0] += ms / 1000.0
        engine.tick(sim_time[0])

    def log_step(msg: str) -> None:
        if verbose:
            print(f"[{sim_time[0]*1000:6.1f} ms] {msg}")

    if verbose:
        print(f"=== WayPad MOBA Simulator | Profile: {profile.name} ===")

    # 1. Left stick movement
    log_step("1) Gạt Analog Trái (LS) lên-phải để di chuyển...")
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.75, y=-0.65))
    advance(15)

    # 2. L1 + Right Stick circular aim + release to cast
    log_step("2) Nhấn giữ L1 (Chiêu 1) + xoay Analog Phải (RS) ngắm hướng...")
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=True))
    advance(15)
    for deg in (0, 45, 90, 135):
        rad = math.radians(deg)
        engine.handle_event(
            GamepadEvent(kind="right_stick", x=math.cos(rad) * 0.9, y=math.sin(rad) * 0.9)
        )
        advance(10)
    log_step("   -> Thả L1 để tung chiêu!")
    engine.handle_event(GamepadEvent(kind="button", button="L1", pressed=False))
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=0.0))
    advance(15)

    # 3. R2 Ult + aim + B Cancel Skill
    log_step("3) Nhấn giữ R2 (Chiêu cuối) + gạt RS ngắm, sau đó bấm B để HỦY CHIÊU...")
    engine.handle_event(GamepadEvent(kind="button", button="R2", pressed=True))
    advance(15)
    engine.handle_event(GamepadEvent(kind="right_stick", x=-0.85, y=-0.45))
    advance(15)
    engine.handle_event(GamepadEvent(kind="button", button="B", pressed=True))
    for _ in range(6):
        advance(12)
    engine.handle_event(GamepadEvent(kind="button", button="B", pressed=False))
    engine.handle_event(GamepadEvent(kind="button", button="R2", pressed=False))
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=0.0))
    advance(10)

    # 4. Simultaneous Multi-Touch Combo: Moving (LS) + R1 Aim + L2 Flash + A Attack
    log_step("4) Combo đa điểm: Di chuyển (LS) + Giữ R1 ngắm + L2 Tốc Biến + A đánh thường...")
    engine.handle_event(GamepadEvent(kind="button", button="R1", pressed=True))
    advance(15)
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.95, y=0.0))
    advance(10)
    engine.handle_event(GamepadEvent(kind="button", button="L2", pressed=True))
    advance(15)
    engine.handle_event(GamepadEvent(kind="button", button="A", pressed=True))
    advance(10)
    active_count = len(touch.active_points())
    log_step(f"   -> Số ngón tay chạm đồng thời (Multi-Touch): {active_count} ngón")

    # Release everything cleanly
    engine.handle_event(GamepadEvent(kind="button", button="A", pressed=False))
    engine.handle_event(GamepadEvent(kind="button", button="L2", pressed=False))
    engine.handle_event(GamepadEvent(kind="button", button="R1", pressed=False))
    engine.handle_event(GamepadEvent(kind="right_stick", x=0.0, y=0.0))
    engine.handle_event(GamepadEvent(kind="left_stick", x=0.0, y=0.0))
    advance(10)

    downs = sum(1 for ev in touch.events if ev.kind == "down")
    moves = sum(1 for ev in touch.events if ev.kind == "move")
    ups = sum(1 for ev in touch.events if ev.kind == "up")

    if verbose:
        print(
            f"=== Hoàn tất mô phỏng: {len(touch.events)} sự kiện MT "
            f"(DOWN={downs}, MOVE={moves}, UP={ups}) | "
            f"Ngón đang giữ còn lại={len(touch.active_points())} | BTN_TOUCH={touch.btn_touch_state} ==="
        )
        print("Chi tiết 12 sự kiện mẫu cuối:")
        for ev in touch.events[-12:]:
            px, py = profile.viewport.norm_to_pixels(ev.nx, ev.ny)
            extra = f" BTN_TOUCH={ev.btn_touch}" if ev.btn_touch is not None else ""
            print(
                f"  slot={ev.slot} {ev.kind:4s} tid={ev.tracking_id:3d} "
                f"px=({px:6.1f}, {py:6.1f}) uinput=({ev.ux:5d}, {ev.uy:5d}) "
                f"tag={ev.tag or '-':4s}{extra}"
            )

    return {
        "total_events": len(touch.events),
        "downs": downs,
        "moves": moves,
        "ups": ups,
        "max_concurrent_simulated": active_count,
        "remaining_active": len(touch.active_points()),
        "final_btn_touch": touch.btn_touch_state,
    }
