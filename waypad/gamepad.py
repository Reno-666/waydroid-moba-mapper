"""Linux evdev gamepad discovery, normalization, single-source trigger binding, and grab support."""

from __future__ import annotations

import logging
import select
import threading
from dataclasses import dataclass, field
from typing import Callable

from waypad.config import GamepadSettings

log = logging.getLogger(__name__)


@dataclass
class AxisRange:
    min_val: int = -32768
    max_val: int = 32767
    flat: int = 0
    rest_val: int | None = None


@dataclass
class GamepadInfo:
    path: str
    name: str
    phys: str = ""
    has_analog_triggers: bool = False
    has_rx_ry: bool = True
    axes: dict[int, AxisRange] = field(default_factory=dict)


@dataclass
class GamepadEvent:
    """Normalized logical gamepad event consumed by MobaMapperEngine."""

    kind: str  # "left_stick" | "right_stick" | "button" | "trigger"
    button: str = ""
    pressed: bool = False
    x: float = 0.0
    y: float = 0.0
    value: float = 0.0


def normalize_stick(val: int, axis: AxisRange) -> float:
    """Normalize a signed/unsigned stick axis into [-1.0, 1.0]."""
    span = axis.max_val - axis.min_val
    if span <= 0:
        return 0.0
    mid = (axis.max_val + axis.min_val) / 2.0
    half = span / 2.0
    norm = (val - mid) / half
    return max(-1.0, min(1.0, norm))


def normalize_trigger(val: int, axis: AxisRange) -> float:
    """Normalize an analog trigger axis into [0.0, 1.0].

    Handles:
    - Standard unsigned triggers: 0..255, 0..1023
    - Full signed triggers: -32768..32767 (rest_val near -32768)
    - Half-range signed triggers: -32768..32767 where rest_val is near 0 (positive half only)
    """
    eff_min = axis.min_val
    if (
        axis.min_val < 0
        and axis.max_val > 0
        and axis.rest_val is not None
        and abs(axis.rest_val) < (axis.max_val * 0.15)
    ):
        eff_min = 0
    span = axis.max_val - eff_min
    if span <= 0:
        return 0.0
    norm = (val - eff_min) / span
    return max(0.0, min(1.0, norm))


def list_gamepads() -> list[GamepadInfo]:
    """Scan /dev/input/event* and return connected gamepads/controllers."""
    try:
        from evdev import InputDevice, ecodes as e, list_devices
    except ImportError:
        return []

    found: list[GamepadInfo] = []
    for path in sorted(list_devices()):
        dev = None
        try:
            dev = InputDevice(path)
            if "WayPad-MOBA" in (dev.name or ""):
                continue
            caps = dev.capabilities()
            keys = set(caps.get(e.EV_KEY, []))
            abs_list = caps.get(e.EV_ABS, [])
            abs_codes = {code for code, _ in abs_list}

            has_gamepad_btn = bool(
                keys.intersection(
                    {e.BTN_SOUTH, e.BTN_EAST, e.BTN_NORTH, e.BTN_WEST, e.BTN_TL, e.BTN_TR}
                )
            )
            has_axes = e.ABS_X in abs_codes and e.ABS_Y in abs_codes
            if not (has_gamepad_btn and has_axes):
                continue

            axes: dict[int, AxisRange] = {}
            for code, info in abs_list:
                axes[code] = AxisRange(
                    min_val=info.min,
                    max_val=info.max,
                    flat=info.flat,
                    rest_val=info.value,
                )

            has_rx_ry = (e.ABS_RX in abs_codes) and (e.ABS_RY in abs_codes)
            has_analog_triggers = (
                (has_rx_ry and ((e.ABS_Z in abs_codes) or (e.ABS_RZ in abs_codes)))
                or (e.ABS_BRAKE in abs_codes)
                or (e.ABS_GAS in abs_codes)
            )

            found.append(
                GamepadInfo(
                    path=dev.path,
                    name=dev.name or path,
                    phys=dev.phys or "",
                    has_analog_triggers=has_analog_triggers,
                    has_rx_ry=has_rx_ry,
                    axes=axes,
                )
            )
        except (PermissionError, OSError):
            continue
        finally:
            if dev is not None:
                try:
                    dev.close()
                except OSError:
                    pass
    return found


class GamepadEventDecoder:
    """Translates raw evdev (ev_type, code, value) events into normalized GamepadEvents.

    Fixes cross-controller edge cases:
    - Single-source trigger locking per side (`l2_source`, `r2_source`) so controllers
      that emit BOTH digital BTN_TL2/BTN_TR2 AND analog ABS_Z/ABS_RZ/ABS_BRAKE/ABS_GAS
      (DualShock 4, DualSense, Xbox Bluetooth hid-microsoft, 8BitDo, GameSir, Flydigi)
      NEVER fight each other and accidentally release a held skill!
    - Signed-axis baseline calibration so resting triggers at 0 never stick at 50%.
    - Supports both standard X-Input (RX/RY + Z/RZ) and Bluetooth/D-Input (Z/RZ RS + BRAKE/GAS or digital L2/R2).
    """

    def __init__(
        self,
        axes: dict[int, AxisRange],
        settings: GamepadSettings | None = None,
        has_rx_ry: bool = True,
        has_analog_triggers: bool = True,
    ) -> None:
        from evdev import ecodes as e

        self._e = e
        self.axes = axes
        self.settings = settings or GamepadSettings()
        self.use_z_as_right_stick = self.settings.swap_dinput_right_stick or (not has_rx_ry)

        # Lock L2 and R2 each to ONE authoritative source so two codes can never conflict!
        if self.use_z_as_right_stick:
            self.l2_source: str = "ABS_BRAKE" if (has_analog_triggers and e.ABS_BRAKE in axes) else "BTN_TL2"
            self.r2_source: str = "ABS_GAS" if (has_analog_triggers and e.ABS_GAS in axes) else "BTN_TR2"
        else:
            if has_analog_triggers and e.ABS_Z in axes:
                self.l2_source = "ABS_Z"
            elif has_analog_triggers and e.ABS_BRAKE in axes:
                self.l2_source = "ABS_BRAKE"
            else:
                self.l2_source = "BTN_TL2"

            if has_analog_triggers and e.ABS_RZ in axes:
                self.r2_source = "ABS_RZ"
            elif has_analog_triggers and e.ABS_GAS in axes:
                self.r2_source = "ABS_GAS"
            else:
                self.r2_source = "BTN_TR2"

        self.has_analog_triggers = (
            self.l2_source != "BTN_TL2" or self.r2_source != "BTN_TR2"
        )

        self.lx = 0.0
        self.ly = 0.0
        self.rx = 0.0
        self.ry = 0.0
        self.l2_val = 0.0
        self.r2_val = 0.0

        self._button_state: dict[str, bool] = {}
        self._hat_x = 0
        self._hat_y = 0

        self._key_map: dict[int, str] = {
            e.BTN_SOUTH: "A",
            e.BTN_EAST: "B",
            e.BTN_NORTH: "X",
            e.BTN_WEST: "Y",
            e.BTN_TL: "L1",
            e.BTN_TR: "R1",
            e.BTN_TL2: "L2",
            e.BTN_TR2: "R2",
            e.BTN_THUMBL: "L3",
            e.BTN_THUMBR: "R3",
            e.BTN_SELECT: "SELECT",
            e.BTN_START: "START",
            e.BTN_DPAD_UP: "DPAD_UP",
            e.BTN_DPAD_DOWN: "DPAD_DOWN",
            e.BTN_DPAD_LEFT: "DPAD_LEFT",
            e.BTN_DPAD_RIGHT: "DPAD_RIGHT",
        }
        self._key_map[e.BTN_X] = "X"
        self._key_map[e.BTN_Y] = "Y"

    def _emit_button_if_changed(self, name: str, pressed: bool, out: list[GamepadEvent]) -> None:
        prev = self._button_state.get(name, False)
        if prev != pressed:
            self._button_state[name] = pressed
            out.append(GamepadEvent(kind="button", button=name, pressed=pressed))

    def _update_analog_trigger(
        self, name: str, value: float, out: list[GamepadEvent]
    ) -> None:
        if name == "L2":
            self.l2_val = value
        else:
            self.r2_val = value
        out.append(GamepadEvent(kind="trigger", button=name, value=value))

        was_pressed = self._button_state.get(name, False)
        press_th = self.settings.trigger_press_threshold
        release_th = min(self.settings.trigger_release_threshold, press_th)
        if not was_pressed and value >= press_th:
            self._emit_button_if_changed(name, True, out)
        elif was_pressed and value <= release_th:
            self._emit_button_if_changed(name, False, out)

    def decode(self, ev_type: int, code: int, value: int) -> list[GamepadEvent]:
        e = self._e
        out: list[GamepadEvent] = []

        if ev_type == e.EV_KEY:
            if value == 2:  # Ignore key auto-repeat
                return out
            logical = self._key_map.get(code)
            if logical is None:
                return out
            if logical == "L2" and self.l2_source != "BTN_TL2":
                return out
            if logical == "R2" and self.r2_source != "BTN_TR2":
                return out
            if logical == "L2":
                self.l2_val = 1.0 if value == 1 else 0.0
                out.append(GamepadEvent(kind="trigger", button="L2", value=self.l2_val))
            elif logical == "R2":
                self.r2_val = 1.0 if value == 1 else 0.0
                out.append(GamepadEvent(kind="trigger", button="R2", value=self.r2_val))
            self._emit_button_if_changed(logical, value == 1, out)
            return out

        if ev_type == e.EV_ABS:
            axis = self.axes.get(code)
            if code == e.ABS_X and axis is not None:
                self.lx = normalize_stick(value, axis)
                out.append(GamepadEvent(kind="left_stick", x=self.lx, y=self.ly))
            elif code == e.ABS_Y and axis is not None:
                self.ly = normalize_stick(value, axis)
                out.append(GamepadEvent(kind="left_stick", x=self.lx, y=self.ly))
            elif code == e.ABS_RX and not self.use_z_as_right_stick and axis is not None:
                self.rx = normalize_stick(value, axis)
                out.append(GamepadEvent(kind="right_stick", x=self.rx, y=self.ry))
            elif code == e.ABS_RY and not self.use_z_as_right_stick and axis is not None:
                self.ry = normalize_stick(value, axis)
                out.append(GamepadEvent(kind="right_stick", x=self.rx, y=self.ry))
            elif code == e.ABS_Z and axis is not None:
                if self.use_z_as_right_stick:
                    self.rx = normalize_stick(value, axis)
                    out.append(GamepadEvent(kind="right_stick", x=self.rx, y=self.ry))
                elif self.l2_source == "ABS_Z":
                    self._update_analog_trigger("L2", normalize_trigger(value, axis), out)
            elif code == e.ABS_RZ and axis is not None:
                if self.use_z_as_right_stick:
                    self.ry = normalize_stick(value, axis)
                    out.append(GamepadEvent(kind="right_stick", x=self.rx, y=self.ry))
                elif self.r2_source == "ABS_RZ":
                    self._update_analog_trigger("R2", normalize_trigger(value, axis), out)
            elif code == e.ABS_BRAKE and axis is not None and self.l2_source == "ABS_BRAKE":
                self._update_analog_trigger("L2", normalize_trigger(value, axis), out)
            elif code == e.ABS_GAS and axis is not None and self.r2_source == "ABS_GAS":
                self._update_analog_trigger("R2", normalize_trigger(value, axis), out)
            elif code == e.ABS_HAT0X:
                self._hat_x = value
                self._emit_button_if_changed("DPAD_LEFT", value < 0, out)
                self._emit_button_if_changed("DPAD_RIGHT", value > 0, out)
            elif code == e.ABS_HAT0Y:
                self._hat_y = value
                self._emit_button_if_changed("DPAD_UP", value < 0, out)
                self._emit_button_if_changed("DPAD_DOWN", value > 0, out)

        return out

    def decode_batch(self, raw_events) -> list[GamepadEvent]:
        """Decode a batch of raw evdev events, coalescing per-frame stick/trigger moves.

        Eliminates X-then-Y stair-stepping and halves redundant touch_move packets on
        250–1000 Hz controllers (DualShock 4 / DualSense / Xbox) while preserving every
        button press/release edge in exact order.
        """
        e = self._e
        out: list[GamepadEvent] = []
        pending_ls: GamepadEvent | None = None
        pending_rs: GamepadEvent | None = None
        pending_trig: dict[str, GamepadEvent] = {}

        def _flush_axes() -> None:
            nonlocal pending_ls, pending_rs
            if pending_ls is not None:
                out.append(pending_ls)
                pending_ls = None
            if pending_rs is not None:
                out.append(pending_rs)
                pending_rs = None
            if pending_trig:
                out.extend(pending_trig.values())
                pending_trig.clear()

        for raw_ev in raw_events:
            if raw_ev.type == e.EV_SYN and raw_ev.code == e.SYN_REPORT:
                _flush_axes()
                continue
            for ev in self.decode(raw_ev.type, raw_ev.code, raw_ev.value):
                if ev.kind == "left_stick":
                    pending_ls = ev
                elif ev.kind == "right_stick":
                    pending_rs = ev
                elif ev.kind == "trigger":
                    pending_trig[ev.button] = ev
                else:
                    # Flush latest stick/trigger state right before any button edge so
                    # skill press/release always sees the exact concurrent stick vector!
                    _flush_axes()
                    out.append(ev)

        _flush_axes()
        return out


class GamepadReaderThread(threading.Thread):
    """Background evdev polling loop with exclusive EVIOCGRAB and clean disconnect handling."""

    def __init__(
        self,
        device_path: str,
        settings: GamepadSettings,
        on_event: Callable[[GamepadEvent], None],
        on_error: Callable[[str], None] | None = None,
        grab: bool | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(daemon=True, name="WayPad-GamepadReader")
        self.device_path = device_path
        self.settings = settings
        self.on_event = on_event
        self.on_error = on_error
        self.grab = settings.grab_gamepad if grab is None else grab
        self.on_log = on_log
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        from evdev import InputDevice, ecodes as e

        dev = None
        grabbed = False
        try:
            dev = InputDevice(self.device_path)
            if self.grab:
                try:
                    dev.grab()
                    grabbed = True
                    log.info("Exclusive EVIOCGRAB enabled on %s", dev.name)
                    if self.on_log:
                        self.on_log(f"Đã khóa độc quyền tay cầm (EVIOCGRAB): {dev.name}")
                except OSError as exc:
                    log.warning("Could not grab gamepad exclusively: %s", exc)
                    if self.on_log:
                        self.on_log(f"Cảnh báo: không thể khóa EVIOCGRAB ({exc}), tiếp tục đọc chia sẻ.")

            caps = dev.capabilities()
            abs_list = caps.get(e.EV_ABS, [])
            axes = {
                code: AxisRange(
                    min_val=info.min,
                    max_val=info.max,
                    flat=info.flat,
                    rest_val=info.value,
                )
                for code, info in abs_list
            }
            has_rx_ry = (e.ABS_RX in axes) and (e.ABS_RY in axes)
            has_analog_triggers = (
                (has_rx_ry and ((e.ABS_Z in axes) or (e.ABS_RZ in axes)))
                or (e.ABS_BRAKE in axes)
                or (e.ABS_GAS in axes)
            )

            decoder = GamepadEventDecoder(
                axes=axes,
                settings=self.settings,
                has_rx_ry=has_rx_ry,
                has_analog_triggers=has_analog_triggers,
            )
            if self.on_log:
                rs_mode = "ABS_Z/RZ (D-Input/BT)" if decoder.use_z_as_right_stick else "ABS_RX/RY"
                self.on_log(
                    f"Cấu hình tay cầm: RS={rs_mode} | L2={decoder.l2_source} | R2={decoder.r2_source}"
                )

            while not self._stop_event.is_set():
                r, _, _ = select.select([dev.fd], [], [], 0.02)
                if not r:
                    continue
                for logical_ev in decoder.decode_batch(dev.read()):
                    self.on_event(logical_ev)
        except OSError as exc:
            if not self._stop_event.is_set():
                msg = f"Mất kết nối tay cầm ({self.device_path}): {exc}"
                log.error(msg)
                if self.on_error:
                    self.on_error(msg)
        except Exception as exc:  # pragma: no cover - defensive runtime guard
            if not self._stop_event.is_set():
                msg = f"Lỗi đọc tay cầm: {exc}"
                log.exception(msg)
                if self.on_error:
                    self.on_error(msg)
        finally:
            if dev is not None:
                if grabbed:
                    try:
                        dev.ungrab()
                    except OSError:
                        pass
                try:
                    dev.close()
                except OSError:
                    pass
