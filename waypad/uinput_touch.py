"""Virtual Multi-Touch Touchscreen backends: fixed Linux uinput MT-B + Mock backend."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from waypad.config import ViewportConfig

log = logging.getLogger(__name__)

ABS_MAX = 32767
MAX_SLOTS = 10


@dataclass
class TouchPoint:
    slot: int
    tracking_id: int
    nx: float
    ny: float
    ux: int
    uy: int
    tag: str = ""


class TouchBackend(Protocol):
    """Abstract multi-touch output interface (Waydroid Direct, uinput, or simulator)."""

    def touch_down(self, slot: int, nx: float, ny: float, tag: str = "") -> TouchPoint: ...
    def touch_move(self, slot: int, nx: float, ny: float) -> TouchPoint | None: ...
    def touch_up(self, slot: int) -> None: ...
    def release_all(self) -> None: ...
    def active_points(self) -> dict[int, TouchPoint]: ...
    def set_viewport(self, viewport: ViewportConfig) -> None: ...
    def close(self) -> None: ...


class BaseTouchBackend:
    """Shared Protocol-B slot state machine with round-robin slot allocation & thread safety."""

    def __init__(self, viewport: ViewportConfig | None = None, abs_max_x: int = ABS_MAX, abs_max_y: int = ABS_MAX) -> None:
        self._viewport = viewport or ViewportConfig()
        self._abs_max_x = abs_max_x
        self._abs_max_y = abs_max_y
        self._lock = threading.RLock()
        self._slots: dict[int, TouchPoint] = {}
        self._tracking_counter: int = 1
        self._primary_slot: int | None = None
        self._rr_cursor: int = 1  # Round-robin cursor across slots 1..9 to avoid rapid reuse races

    def set_viewport(self, viewport: ViewportConfig) -> None:
        with self._lock:
            self._viewport = viewport

    def active_points(self) -> dict[int, TouchPoint]:
        with self._lock:
            return {
                s: TouchPoint(p.slot, p.tracking_id, p.nx, p.ny, p.ux, p.uy, p.tag)
                for s, p in self._slots.items()
            }

    def allocate_slot(self, reserved_slots: set[int] | None = None) -> int:
        """Allocate a free MT slot using round-robin so consecutive skill presses never race on the same slot."""
        reserved = reserved_slots or set()
        with self._lock:
            candidates = [s for s in range(MAX_SLOTS) if s not in reserved]
            if not candidates:
                raise RuntimeError("No candidate multi-touch slots available.")
            start_idx = 0
            for idx, s in enumerate(candidates):
                if s >= self._rr_cursor:
                    start_idx = idx
                    break
            ordered = candidates[start_idx:] + candidates[:start_idx]
            for slot in ordered:
                if slot not in self._slots:
                    next_idx = (candidates.index(slot) + 1) % len(candidates)
                    self._rr_cursor = candidates[next_idx]
                    return slot
        raise RuntimeError("No free multi-touch slots available (all 10 slots active).")

    def _next_tracking_id(self) -> int:
        self._tracking_counter += 1
        if self._tracking_counter > 65000:
            self._tracking_counter = 1
        return self._tracking_counter

    def _norm_to_coords(self, nx: float, ny: float) -> tuple[int, int]:
        if self._abs_max_x == self._abs_max_y:
            return self._viewport.norm_to_uinput(nx, ny, self._abs_max_x)
        nx_c = max(0.0, min(1.0, nx))
        ny_c = max(0.0, min(1.0, ny))
        return int(round(nx_c * self._abs_max_x)), int(round(ny_c * self._abs_max_y))

    def touch_down(self, slot: int, nx: float, ny: float, tag: str = "") -> TouchPoint:
        with self._lock:
            if not (0 <= slot < MAX_SLOTS):
                raise ValueError(f"Invalid MT slot: {slot}")
            ux, uy = self._norm_to_coords(nx, ny)
            was_empty = len(self._slots) == 0
            tid = self._next_tracking_id()
            pt = TouchPoint(
                slot=slot,
                tracking_id=tid,
                nx=max(0.0, min(1.0, nx)),
                ny=max(0.0, min(1.0, ny)),
                ux=ux,
                uy=uy,
                tag=tag,
            )
            self._slots[slot] = pt
            if self._primary_slot is None:
                self._primary_slot = slot
            self._emit_down(pt, first_finger=was_empty, is_primary=(slot == self._primary_slot))
            return pt

    def touch_move(self, slot: int, nx: float, ny: float) -> TouchPoint | None:
        with self._lock:
            pt = self._slots.get(slot)
            if pt is None:
                return None
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            ux, uy = self._norm_to_coords(nx, ny)
            if ux == pt.ux and uy == pt.uy:
                pt.nx, pt.ny = nx, ny
                return pt
            pt.nx, pt.ny, pt.ux, pt.uy = nx, ny, ux, uy
            self._emit_move(pt, is_primary=(slot == self._primary_slot))
            return pt

    def touch_up(self, slot: int) -> None:
        with self._lock:
            pt = self._slots.pop(slot, None)
            if pt is None:
                return
            now_empty = len(self._slots) == 0
            if self._primary_slot == slot:
                self._primary_slot = next(iter(self._slots), None)
            self._emit_up(slot, last_finger=now_empty)

    def release_all(self) -> None:
        with self._lock:
            for slot in list(self._slots.keys()):
                self.touch_up(slot)

    def _emit_down(self, pt: TouchPoint, first_finger: bool, is_primary: bool) -> None:
        raise NotImplementedError

    def _emit_move(self, pt: TouchPoint, is_primary: bool) -> None:
        raise NotImplementedError

    def _emit_up(self, slot: int, last_finger: bool) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.release_all()


class UInputTouchDevice(BaseTouchBackend):
    """Real Linux uinput virtual multi-touch screen (strict Protocol B, clean for libinput & Wayland).

    Key stability fixes over naive uinput touchscreens:
    - Does NOT declare ABS_MT_TOUCH_MAJOR or ABS_MT_PRESSURE (prevents Waydroid EventHub
      out-of-range touch-major > 15 issues and prevents libinput palm rejection canceling touches).
    - Emits pure MT-B slot updates (no competing single-touch ABS_X/ABS_Y jumps during multi-finger).
    - Waits briefly after UI_DEV_CREATE so udev/libinput finishes attaching ID_INPUT_TOUCHSCREEN.
    - Guarantees position events are never silently deduplicated by kernel input.c on repeated taps.
    """

    def __init__(
        self,
        viewport: ViewportConfig | None = None,
        device_name: str = "WayPad-MOBA-Touchscreen",
    ) -> None:
        super().__init__(viewport, abs_max_x=ABS_MAX, abs_max_y=ABS_MAX)
        try:
            from evdev import AbsInfo, UInput, ecodes as e
        except ImportError as exc:
            raise RuntimeError(
                "Thư viện 'evdev' chưa được cài đặt. Chạy: pip install evdev"
            ) from exc

        self._e = e
        self._last_slot_xy: dict[int, tuple[int, int]] = {}
        self._current_slot: int = -1

        # Declare ABS_X/Y in capabilities so both older and newer libinput versions set is_mt=1,
        # while emitting pure MT-B ABS_MT_* events during operation.
        cap = {
            e.EV_ABS: [
                (e.ABS_X, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_Y, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_MT_SLOT, AbsInfo(0, 0, MAX_SLOTS - 1, 0, 0, 0)),
                (e.ABS_MT_TRACKING_ID, AbsInfo(0, 0, 65535, 0, 0, 0)),
                (e.ABS_MT_POSITION_X, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_MT_POSITION_Y, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
            ],
            e.EV_KEY: [e.BTN_TOUCH],
        }
        try:
            self._ui = UInput(
                cap,
                name=device_name,
                version=0x1,
                input_props=[e.INPUT_PROP_DIRECT],
            )
        except PermissionError as exc:
            raise PermissionError(
                "Không có quyền mở /dev/uinput. Hãy chạy './install.sh' để cài udev rules "
                "hoặc chạy tạm với sudo."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Không thể tạo thiết bị ảo /dev/uinput ({exc}). "
                "Kiểm tra kernel module 'uinput' đã được nạp: sudo modprobe uinput"
            ) from exc

        # Give udev & libinput time to classify ID_INPUT_TOUCHSCREEN before injecting touches
        time.sleep(0.15)
        log.info("Created clean MT-B uinput virtual touchscreen: %s", device_name)

    def _select_slot(self, slot: int) -> None:
        if self._current_slot != slot:
            self._ui.write(self._e.EV_ABS, self._e.ABS_MT_SLOT, slot)
            self._current_slot = slot

    def _emit_down(self, pt: TouchPoint, first_finger: bool, is_primary: bool) -> None:
        e = self._e
        ui = self._ui
        ux, uy = pt.ux, pt.uy
        # Avoid kernel input_handle_abs_event dropping identical POS_X/Y on slot reuse
        if self._last_slot_xy.get(pt.slot) == (ux, uy):
            ux = ux + 1 if ux < ABS_MAX else ux - 1
        self._last_slot_xy[pt.slot] = (ux, uy)

        self._select_slot(pt.slot)
        ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, pt.tracking_id)
        ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, ux)
        ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, uy)
        if first_finger:
            ui.write(e.EV_KEY, e.BTN_TOUCH, 1)
        ui.syn()

    def _emit_move(self, pt: TouchPoint, is_primary: bool) -> None:
        e = self._e
        ui = self._ui
        self._last_slot_xy[pt.slot] = (pt.ux, pt.uy)
        self._select_slot(pt.slot)
        ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, pt.ux)
        ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, pt.uy)
        ui.syn()

    def _emit_up(self, slot: int, last_finger: bool) -> None:
        e = self._e
        ui = self._ui
        self._select_slot(slot)
        ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
        if last_finger:
            ui.write(e.EV_KEY, e.BTN_TOUCH, 0)
        ui.syn()

    def close(self) -> None:
        try:
            super().close()
        finally:
            if getattr(self, "_ui", None) is not None:
                self._ui.close()
                self._ui = None


@dataclass
class RecordedTouchEvent:
    kind: str  # "down" | "move" | "up"
    slot: int
    tracking_id: int
    ux: int
    uy: int
    nx: float
    ny: float
    btn_touch: int | None
    tag: str = ""


class MockTouchDevice(BaseTouchBackend):
    """In-memory virtual touchscreen for dry-run simulation, GUI preview, and unit tests."""

    def __init__(self, viewport: ViewportConfig | None = None, record: bool = True) -> None:
        super().__init__(viewport)
        self.record = record
        self.events: list[RecordedTouchEvent] = []
        self.btn_touch_state: int = 0

    def _emit_down(self, pt: TouchPoint, first_finger: bool, is_primary: bool) -> None:
        btn = None
        if first_finger:
            self.btn_touch_state = 1
            btn = 1
        if self.record:
            self.events.append(
                RecordedTouchEvent(
                    kind="down",
                    slot=pt.slot,
                    tracking_id=pt.tracking_id,
                    ux=pt.ux,
                    uy=pt.uy,
                    nx=pt.nx,
                    ny=pt.ny,
                    btn_touch=btn,
                    tag=pt.tag,
                )
            )

    def _emit_move(self, pt: TouchPoint, is_primary: bool) -> None:
        if self.record:
            self.events.append(
                RecordedTouchEvent(
                    kind="move",
                    slot=pt.slot,
                    tracking_id=pt.tracking_id,
                    ux=pt.ux,
                    uy=pt.uy,
                    nx=pt.nx,
                    ny=pt.ny,
                    btn_touch=None,
                    tag=pt.tag,
                )
            )

    def _emit_up(self, slot: int, last_finger: bool) -> None:
        btn = None
        if last_finger:
            self.btn_touch_state = 0
            btn = 0
        if self.record:
            self.events.append(
                RecordedTouchEvent(
                    kind="up",
                    slot=slot,
                    tracking_id=-1,
                    ux=0,
                    uy=0,
                    nx=0.0,
                    ny=0.0,
                    btn_touch=btn,
                )
            )
