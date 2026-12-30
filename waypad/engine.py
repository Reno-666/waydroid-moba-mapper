"""Core MOBA mapping engine: Left-Stick Joystick, L1/L2/R1/R2 + Right-Stick Skill Aim, Cancel, Tap, Camera Pan."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from waypad.config import ButtonMapping, Profile
from waypad.gamepad import GamepadEvent
from waypad.uinput_touch import BaseTouchBackend, TouchPoint

log = logging.getLogger(__name__)

JOYSTICK_SLOT = 0
RESERVED_SLOTS = {JOYSTICK_SLOT}


def apply_radial_deadzone(
    x: float, y: float, deadzone: float, curve: float = 1.0
) -> tuple[float, float, float]:
    """Apply smooth radial deadzone rescaling and response curve.

    Returns (out_x, out_y, magnitude) where magnitude is in [0.0, 1.0].
    """
    mag = math.hypot(x, y)
    dz = max(0.0, min(0.95, deadzone))
    if mag <= dz or mag == 0.0:
        return 0.0, 0.0, 0.0

    clamped = min(1.0, mag)
    scaled = (clamped - dz) / (1.0 - dz)
    if curve != 1.0 and curve > 0.0:
        scaled = scaled ** curve

    ux = (x / mag) * scaled
    uy = (y / mag) * scaled
    return ux, uy, scaled


@dataclass
class _ActiveSkill:
    button: str
    mapping: ButtonMapping
    slot: int
    pressed_at: float
    current_x: float
    current_y: float
    aim_engaged: bool = False
    has_aimed: bool = False
    canceled: bool = False


@dataclass
class _ActiveTap:
    button: str
    mapping: ButtonMapping
    slot: int


@dataclass
class _ActiveTurbo:
    button: str
    mapping: ButtonMapping
    slot: int | None = None
    is_down: bool = False
    next_toggle_at: float = 0.0


@dataclass
class _CancelSlide:
    slot: int
    start_x: float
    start_y: float
    target_x: float
    target_y: float
    started_at: float
    slide_duration: float
    hold_duration: float
    steps: int
    last_step: int = 0


@dataclass
class EngineSnapshot:
    """Thread-safe telemetry snapshot used by the PyQt6 Studio & transparent Overlay."""

    lx: float = 0.0
    ly: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    l2: float = 0.0
    r2: float = 0.0
    pressed_buttons: set[str] = field(default_factory=set)
    active_skill_button: str | None = None
    aim_origin: tuple[float, float] | None = None
    aim_target: tuple[float, float] | None = None
    touches: list[TouchPoint] = field(default_factory=list)
    recent_logs: list[str] = field(default_factory=list)


class MobaMapperEngine:
    """Stateful multi-touch MOBA mapper driven by normalized GamepadEvents."""

    def __init__(
        self,
        profile: Profile,
        touch: BaseTouchBackend,
        clock: Callable[[], float] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.profile = profile
        self.touch = touch
        self._clock = clock or time.monotonic
        self._on_log = on_log
        self._logs: deque[str] = deque(maxlen=60)
        self._last_snapshot = EngineSnapshot()

        self.touch.set_viewport(profile.viewport)

        # Analog stick & trigger raw values
        self.lx = 0.0
        self.ly = 0.0
        self.rx = 0.0
        self.ry = 0.0
        self.l2_val = 0.0
        self.r2_val = 0.0

        # State trackers
        self._pressed_buttons: set[str] = set()
        self._joy_active = False
        self._joy_pending_drag_at: float | None = None
        self._active_skills: list[_ActiveSkill] = []
        self._canceled_buttons: set[str] = set()
        self._active_taps: dict[str, _ActiveTap] = {}
        self._active_turbos: dict[str, _ActiveTurbo] = {}
        self._cancel_slides: list[_CancelSlide] = []
        self._camera_pan_slot: int | None = None

        # Background tick thread for smooth delayed aim, cancel slides, and turbo taps
        self._tick_stop = threading.Event()
        self._tick_thread: threading.Thread | None = None

    def add_log(self, message: str) -> None:
        with self._lock:
            self._logs.append(message)
        if self._on_log is not None:
            self._on_log(message)

    def set_profile(self, profile: Profile) -> None:
        """Hot-swap the active profile safely, releasing any currently held virtual touches."""
        with self._lock:
            self.release_all()
            self.profile = profile
            self.touch.set_viewport(profile.viewport)

    def start_ticker(self) -> None:
        """Start the background 120Hz scheduler thread for delayed drags, cancel slides & turbo."""
        if self._tick_thread is not None and self._tick_thread.is_alive():
            return
        self._tick_stop.clear()
        self._tick_thread = threading.Thread(
            target=self._tick_loop, daemon=True, name="WayPad-EngineTicker"
        )
        self._tick_thread.start()

    def stop_ticker(self) -> None:
        self._tick_stop.set()
        if self._tick_thread is not None:
            self._tick_thread.join(timeout=1.0)
            self._tick_thread = None

    def _tick_loop(self) -> None:
        hz = max(30, min(500, self.profile.gamepad.poll_rate_hz))
        interval = 1.0 / hz
        while not self._tick_stop.is_set():
            self.tick()
            self._tick_stop.wait(interval)

    def release_all(self) -> None:
        """Lift every virtual finger and reset internal active state."""
        with self._lock:
            self._pressed_buttons.clear()
            self._joy_active = False
            self._joy_pending_drag_at = None
            self._active_skills.clear()
            self._canceled_buttons.clear()
            self._active_taps.clear()
            self._active_turbos.clear()
            self._cancel_slides.clear()
            self._camera_pan_slot = None
            self.touch.release_all()

    def handle_event(self, ev: GamepadEvent) -> None:
        """Process a single normalized GamepadEvent."""
        with self._lock:
            if ev.kind == "left_stick":
                self.lx = ev.x
                self.ly = ev.y
                self._update_joystick()
            elif ev.kind == "right_stick":
                self.rx = ev.x
                self.ry = ev.y
                self._update_right_stick()
            elif ev.kind == "trigger":
                if ev.button == "L2":
                    self.l2_val = ev.value
                elif ev.button == "R2":
                    self.r2_val = ev.value
            elif ev.kind == "button":
                if ev.pressed:
                    self._pressed_buttons.add(ev.button)
                else:
                    self._pressed_buttons.discard(ev.button)
                self._handle_button(ev.button, ev.pressed)

    def tick(self, now: float | None = None) -> None:
        """Advance time-dependent transitions (delayed initial drag, cancel slides, turbo taps)."""
        with self._lock:
            t = self._clock() if now is None else now

            # 1. Delayed joystick drag after initial center touch
            if self._joy_active and self._joy_pending_drag_at is not None and t >= self._joy_pending_drag_at:
                self._joy_pending_drag_at = None
                self._move_joystick_to_current()

            # 2. Delayed initial aim drag for newly pressed skills when RS is already tilted
            for skill in self._active_skills:
                if not skill.aim_engaged:
                    delay_s = max(0.0, skill.mapping.aim_start_delay_ms / 1000.0)
                    if t - skill.pressed_at >= delay_s:
                        skill.aim_engaged = True
                        if skill is self._top_active_skill():
                            self._apply_aim_to_skill(skill, step_from_center=True)

            # 3. Smooth cancel slides toward the cancel zone
            remaining_slides: list[_CancelSlide] = []
            for slide in self._cancel_slides:
                elapsed = t - slide.started_at
                if elapsed < slide.slide_duration:
                    frac = max(0.0, min(1.0, elapsed / max(1e-6, slide.slide_duration)))
                    step_idx = max(1, int(math.ceil(frac * slide.steps)))
                    if step_idx > slide.last_step:
                        slide.last_step = step_idx
                        p = step_idx / slide.steps
                        nx = slide.start_x + (slide.target_x - slide.start_x) * p
                        ny = slide.start_y + (slide.target_y - slide.start_y) * p
                        self.touch.touch_move(slide.slot, nx, ny)
                    remaining_slides.append(slide)
                elif elapsed < slide.slide_duration + slide.hold_duration:
                    if slide.last_step < slide.steps:
                        slide.last_step = slide.steps
                        self.touch.touch_move(slide.slot, slide.target_x, slide.target_y)
                    remaining_slides.append(slide)
                else:
                    self.touch.touch_up(slide.slot)
                    self.add_log(f"CANCEL hoàn tất -> Touch UP slot={slide.slot}")
            self._cancel_slides = remaining_slides

            # 4. Turbo tap oscillations
            for turbo in self._active_turbos.values():
                if t >= turbo.next_toggle_at:
                    half_period = 0.5 / max(1.0, turbo.mapping.turbo_hz)
                    if turbo.is_down:
                        if turbo.slot is not None:
                            self.touch.touch_up(turbo.slot)
                            turbo.slot = None
                        turbo.is_down = False
                    else:
                        try:
                            slot = self.touch.allocate_slot(RESERVED_SLOTS)
                            self.touch.touch_down(
                                slot, turbo.mapping.x, turbo.mapping.y, tag=turbo.button
                            )
                            turbo.slot = slot
                            turbo.is_down = True
                        except RuntimeError:
                            pass
                    turbo.next_toggle_at = t + half_period

    # ------------------------------------------------------------------
    # Left Stick (Movement Joystick)
    # ------------------------------------------------------------------
    def _update_joystick(self) -> None:
        cfg = self.profile.joystick
        if not cfg.enabled:
            if self._joy_active:
                self._joy_active = False
                self._joy_pending_drag_at = None
                self.touch.touch_up(JOYSTICK_SLOT)
            return

        dx, dy, mag = apply_radial_deadzone(self.lx, self.ly, cfg.deadzone, cfg.curve)
        if mag > 0.0:
            if not self._joy_active:
                self._joy_active = True
                if cfg.initial_touch_center:
                    pt = self.touch.touch_down(JOYSTICK_SLOT, cfg.x, cfg.y, tag="LS")
                    self._joy_pending_drag_at = self._clock() + 0.004
                    self.add_log(f"LS START -> Touch DOWN slot=0 ({pt.ux}, {pt.uy})")
                else:
                    tx, ty = self.profile.viewport.offset_by_radius(
                        cfg.x, cfg.y, dx, dy, cfg.radius
                    )
                    pt = self.touch.touch_down(JOYSTICK_SLOT, tx, ty, tag="LS")
                    self._joy_pending_drag_at = None
                    self.add_log(f"LS START -> Touch DOWN slot=0 ({pt.ux}, {pt.uy})")
            elif self._joy_pending_drag_at is None:
                self._move_joystick_to_current()
            elif self._clock() >= self._joy_pending_drag_at:
                self._joy_pending_drag_at = None
                self._move_joystick_to_current()
        else:
            if self._joy_active:
                self._joy_active = False
                self._joy_pending_drag_at = None
                self.touch.touch_up(JOYSTICK_SLOT)
                self.add_log("LS STOP -> Touch UP slot=0")

    def _move_joystick_to_current(self) -> None:
        cfg = self.profile.joystick
        dx, dy, mag = apply_radial_deadzone(self.lx, self.ly, cfg.deadzone, cfg.curve)
        if mag <= 0.0:
            return
        tx, ty = self.profile.viewport.offset_by_radius(cfg.x, cfg.y, dx, dy, cfg.radius)
        self.touch.touch_move(JOYSTICK_SLOT, tx, ty)

    # ------------------------------------------------------------------
    # Right Stick (Skill Aiming & Optional Camera Pan)
    # ------------------------------------------------------------------
    def _top_active_skill(self) -> _ActiveSkill | None:
        return self._active_skills[-1] if self._active_skills else None

    def _update_right_stick(self) -> None:
        top = self._top_active_skill()
        if top is not None:
            self._release_camera_pan()
            if not top.aim_engaged:
                delay_s = max(0.0, top.mapping.aim_start_delay_ms / 1000.0)
                if self._clock() - top.pressed_at >= delay_s:
                    top.aim_engaged = True
                    self._apply_aim_to_skill(top, step_from_center=True)
                    return
            if top.aim_engaged:
                self._apply_aim_to_skill(top)
            return

        cam = self.profile.camera_pan
        if not cam.enabled:
            self._release_camera_pan()
            return

        dx, dy, mag = apply_radial_deadzone(self.rx, self.ry, cam.deadzone, 1.0)
        if mag > 0.0:
            tx, ty = self.profile.viewport.offset_by_radius(cam.x, cam.y, dx, dy, cam.radius)
            if self._camera_pan_slot is None:
                try:
                    slot = self.touch.allocate_slot(RESERVED_SLOTS)
                    self.touch.touch_down(slot, cam.x, cam.y, tag="CAM")
                    self._camera_pan_slot = slot
                    self.touch.touch_move(slot, tx, ty)
                except RuntimeError:
                    pass
            else:
                self.touch.touch_move(self._camera_pan_slot, tx, ty)
        else:
            self._release_camera_pan()

    def _release_camera_pan(self) -> None:
        if self._camera_pan_slot is not None:
            self.touch.touch_up(self._camera_pan_slot)
            self._camera_pan_slot = None

    def _apply_aim_to_skill(self, skill: _ActiveSkill, step_from_center: bool = False) -> None:
        m = skill.mapping
        ry = -self.ry if m.invert_aim_y else self.ry
        dz = m.aim_deadzone if m.aim_deadzone > 0 else self.profile.gamepad.right_stick_deadzone
        dx, dy, mag = apply_radial_deadzone(self.rx, ry, dz, m.aim_curve)
        if mag > 0.0:
            tx, ty = self.profile.viewport.offset_by_radius(m.x, m.y, dx, dy, m.aim_radius)
            if step_from_center and not skill.has_aimed:
                # Emit midpoint first so Android MOBA gesture recognizers cleanly enter drag-aim mode
                mx = (m.x + tx) * 0.5
                my = (m.y + ty) * 0.5
                self.touch.touch_move(skill.slot, mx, my)
            skill.has_aimed = True
        else:
            if m.keep_last_aim and skill.has_aimed:
                return
            tx, ty = m.x, m.y
        skill.current_x = tx
        skill.current_y = ty
        self.touch.touch_move(skill.slot, tx, ty)

    # ------------------------------------------------------------------
    # Buttons (Skill Aim, Cancel, Tap, Turbo Tap)
    # ------------------------------------------------------------------
    def _handle_button(self, button: str, pressed: bool) -> None:
        mapping = self.profile.get_mapping(button)
        if mapping is None:
            return

        if mapping.action == "skill_aim":
            self._handle_skill_aim_button(mapping, pressed)
        elif mapping.action == "cancel":
            if pressed:
                self._cancel_top_skill()
        elif mapping.action == "tap":
            self._handle_tap_button(mapping, pressed)
        elif mapping.action == "turbo_tap":
            self._handle_turbo_button(mapping, pressed)

    def _handle_skill_aim_button(self, mapping: ButtonMapping, pressed: bool) -> None:
        btn = mapping.button
        if pressed:
            self._release_camera_pan()
            self._canceled_buttons.discard(btn)
            if any(s.button == btn for s in self._active_skills):
                return
            try:
                slot = self.touch.allocate_slot(RESERVED_SLOTS)
            except RuntimeError:
                log.warning("Cannot press skill %s: all MT slots busy", btn)
                return

            now = self._clock()
            pt = self.touch.touch_down(slot, mapping.x, mapping.y, tag=btn)
            self.add_log(
                f"SKILL {btn} ({mapping.label}) GIỮ -> Touch DOWN slot={slot} ({pt.ux}, {pt.uy}) | chờ xoay RS"
            )
            immediate = mapping.aim_start_delay_ms <= 0
            skill = _ActiveSkill(
                button=btn,
                mapping=mapping,
                slot=slot,
                pressed_at=now,
                current_x=mapping.x,
                current_y=mapping.y,
                aim_engaged=immediate,
            )
            self._active_skills.append(skill)
            if immediate:
                self._apply_aim_to_skill(skill, step_from_center=True)
        else:
            if btn in self._canceled_buttons:
                self._canceled_buttons.discard(btn)
                return
            idx = next((i for i, s in enumerate(self._active_skills) if s.button == btn), None)
            if idx is None:
                return
            skill = self._active_skills.pop(idx)
            self.touch.touch_up(skill.slot)
            self.add_log(f"SKILL {btn} THẢ -> Touch UP slot={skill.slot} (Tung chiêu!)")
            remaining = self._top_active_skill()
            if remaining is not None and remaining.aim_engaged:
                self._apply_aim_to_skill(remaining)

    def _cancel_top_skill(self) -> None:
        skill = self._top_active_skill()
        if skill is None:
            return
        self._active_skills.pop()
        self._canceled_buttons.add(skill.button)

        cz = self.profile.cancel_zone
        slide_dur = max(0.0, cz.slide_duration_ms / 1000.0)
        hold_dur = max(0.0, cz.hold_before_release_ms / 1000.0)
        steps = max(1, cz.slide_steps)
        now = self._clock()
        self.add_log(f"CANCEL {skill.button} -> Trượt slot={skill.slot} về vùng hủy ({cz.x:.2f}, {cz.y:.2f})")

        if slide_dur <= 0.0 and hold_dur <= 0.0:
            self.touch.touch_move(skill.slot, cz.x, cz.y)
            self.touch.touch_up(skill.slot)
            return

        p1 = 1.0 / steps
        x1 = skill.current_x + (cz.x - skill.current_x) * p1
        y1 = skill.current_y + (cz.y - skill.current_y) * p1
        self.touch.touch_move(skill.slot, x1, y1)

        self._cancel_slides.append(
            _CancelSlide(
                slot=skill.slot,
                start_x=skill.current_x,
                start_y=skill.current_y,
                target_x=cz.x,
                target_y=cz.y,
                started_at=now,
                slide_duration=slide_dur,
                hold_duration=hold_dur,
                steps=steps,
                last_step=1,
            )
        )

    def _handle_tap_button(self, mapping: ButtonMapping, pressed: bool) -> None:
        btn = mapping.button
        if pressed:
            if btn in self._active_taps:
                return
            try:
                slot = self.touch.allocate_slot(RESERVED_SLOTS)
            except RuntimeError:
                return
            pt = self.touch.touch_down(slot, mapping.x, mapping.y, tag=btn)
            self._active_taps[btn] = _ActiveTap(button=btn, mapping=mapping, slot=slot)
            self.add_log(f"TAP {btn} ({mapping.label}) DOWN -> slot={slot} ({pt.ux}, {pt.uy})")
        else:
            tap = self._active_taps.pop(btn, None)
            if tap is not None:
                self.touch.touch_up(tap.slot)
                self.add_log(f"TAP {btn} UP -> slot={tap.slot}")

    def _handle_turbo_button(self, mapping: ButtonMapping, pressed: bool) -> None:
        btn = mapping.button
        if pressed:
            if btn in self._active_turbos:
                return
            now = self._clock()
            half_period = 0.5 / max(1.0, mapping.turbo_hz)
            try:
                slot = self.touch.allocate_slot(RESERVED_SLOTS)
                self.touch.touch_down(slot, mapping.x, mapping.y, tag=btn)
                self._active_turbos[btn] = _ActiveTurbo(
                    button=btn,
                    mapping=mapping,
                    slot=slot,
                    is_down=True,
                    next_toggle_at=now + half_period,
                )
            except RuntimeError:
                return
        else:
            turbo = self._active_turbos.pop(btn, None)
            if turbo is not None and turbo.slot is not None:
                self.touch.touch_up(turbo.slot)

    # ------------------------------------------------------------------
    # Telemetry for GUI / Overlay
    # ------------------------------------------------------------------
    def get_snapshot(self) -> EngineSnapshot:
        # ponytail: bounded lock wait keeps Qt UI thread responsive (16ms budget) even if a backend stalls;
        # upgrade path if high-rate telemetry is ever needed: lock-free double-buffered snapshot.
        if not self._lock.acquire(timeout=0.01):
            return self._last_snapshot
        try:
            top = self._top_active_skill()
            aim_origin = (top.mapping.x, top.mapping.y) if top is not None else None
            aim_target = (top.current_x, top.current_y) if top is not None else None
            snap = EngineSnapshot(
                lx=self.lx,
                ly=self.ly,
                rx=self.rx,
                ry=self.ry,
                l2=self.l2_val,
                r2=self.r2_val,
                pressed_buttons=set(self._pressed_buttons),
                active_skill_button=top.button if top is not None else None,
                aim_origin=aim_origin,
                aim_target=aim_target,
                touches=list(self.touch.active_points().values()),
                recent_logs=list(self._logs),
            )
            self._last_snapshot = snap
            return snap
        finally:
            self._lock.release()
