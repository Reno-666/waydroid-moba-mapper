"""Linux evdev gamepad discovery, normalization, and cross-controller mapping."""

from __future__ import annotations

import logging
import select
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from waypad.config import GamepadSettings

log = logging.getLogger(__name__)


@dataclass
class AxisRange:
    min_val: int = -32768
    max_val: int = 32767
    flat: int = 0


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
    """Normalize an analog trigger axis (e.g. 0..255, 0..1023, or -32768..32767) into [0.0, 1.0]."""
    span = axis.max_val - axis.min_val
    if span <= 0:
        return 0.0
    norm = (val - axis.min_val) / span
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
            # Ignore our own virtual touchscreen if it's running
            if "WayPad-MOBA" in (dev.name or ""):
                continue
            caps = dev.capabilities()
            keys = set(caps.get(e.EV_KEY, []))
            abs_list = caps.get(e.EV_ABS, [])
            abs_codes = {code for code, _ in abs_list}

            # Standard gamepad heuristic: has face buttons (BTN_SOUTH or BTN_GAMEPAD)
            # and left stick axes (ABS_X, ABS_Y)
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
                axes[code] = AxisRange(min_val=info.min, max_val=info.max, flat=info.flat)

            has_rx_ry = (e.ABS_RX in abs_codes) and (e.ABS_RY in abs_codes)
            has_analog_triggers = (
                has_rx_ry and ((e.ABS_Z in abs_codes) or (e.ABS_RZ in abs_codes))
            ) or (e.ABS_BRAKE in abs_codes or e.ABS_GAS in abs_codes)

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

    Handles Xbox, DualShock 4 / DualSense, Nintendo Switch Pro, and generic Bluetooth/D-Input
    gamepads, including:
      - Trigger hysteresis (ABS_Z / ABS_RZ / ABS_BRAKE / ABS_GAS)
      - Deduplicating DualShock/DualSense simultaneous BTN_TL2 + ABS_Z events
      - D-pad via either ABS_HAT0X/Y or BTN_DPAD_*
      - D-input fallback where right stick is on ABS_Z/ABS_RZ when ABS_RX/ABS_RY are absent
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
        self.has_analog_triggers = has_analog_triggers and not self.use_z_as_right_stick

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
        # Note: On Linux evdev, Xbox/PlayStation X & Y constants can be mapped as:
        # BTN_NORTH (307) = X on Xbox / Triangle on PS; BTN_WEST (308) = Y on Xbox / Square on PS.
        # Keep BTN_NORTH -> X and BTN_WEST -> Y consistently (standard xpad convention: BTN_X=307=BTN_NORTH, BTN_Y=308=BTN_WEST).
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
            if value == 2:  # Ignore key repeat
                return out
            logical = self._key_map.get(code)
            if logical is None:
                return out
            # Avoid double-triggering L2/R2 on DualShock/DualSense which emit both BTN_TL2 and ABS_Z
            if logical in ("L2", "R2") and self.has_analog_triggers:
                # Only use digital trigger if analog axis wasn't present for this side
                axis_code = e.ABS_Z if logical == "L2" else e.ABS_RZ
                alt_code = e.ABS_BRAKE if logical == "L2" else e.ABS_GAS
                if axis_code in self.axes or alt_code in self.axes:
                    return out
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
                else:
                    self._update_analog_trigger("L2", normalize_trigger(value, axis), out)
            elif code == e.ABS_RZ and axis is not None:
                if self.use_z_as_right_stick:
                    self.ry = normalize_stick(value, axis)
                    out.append(GamepadEvent(kind="right_stick", x=self.rx, y=self.ry))
                else:
                    self._update_analog_trigger("R2", normalize_trigger(value, axis), out)
            elif code == e.ABS_BRAKE and axis is not None:
                self._update_analog_trigger("L2", normalize_trigger(value, axis), out)
            elif code == e.ABS_GAS and axis is not None:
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


class GamepadReaderThread(threading.Thread):
    """Background evdev polling loop with clean stop signaling and disconnect handling."""

    def __init__(
        self,
        device_path: str,
        settings: GamepadSettings,
        on_event: Callable[[GamepadEvent], None],
        on_error: Callable[[str], None] | None = None,
        grab: bool = False,
    ) -> None:
        super().__init__(daemon=True, name="WayPad-GamepadReader")
        self.device_path = device_path
        self.settings = settings
        self.on_event = on_event
        self.on_error = on_error
        self.grab = grab
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        from evdev import InputDevice, ecodes as e

        dev = None
        try:
            dev = InputDevice(self.device_path)
            if self.grab:
                try:
                    dev.grab()
                except OSError:
                    log.warning("Could not grab gamepad exclusively; continuing shared read.")

            caps = dev.capabilities()
            abs_list = caps.get(e.EV_ABS, [])
            axes = {
                code: AxisRange(min_val=info.min, max_val=info.max, flat=info.flat)
                for code, info in abs_list
            }
            has_rx_ry = (e.ABS_RX in axes) and (e.ABS_RY in axes)
            has_analog_triggers = (
                has_rx_ry and ((e.ABS_Z in axes) or (e.ABS_RZ in axes))
            ) or (e.ABS_BRAKE in axes or e.ABS_GAS in axes)

            decoder = GamepadEventDecoder(
                axes=axes,
                settings=self.settings,
                has_rx_ry=has_rx_ry,
                has_analog_triggers=has_analog_triggers,
            )

            while not self._stop_event.is_set():
                r, _, _ = select.select([dev.fd], [], [], 0.05)
                if not r:
                    continue
                for raw_ev in dev.read():
                    for logical_ev in decoder.decode(raw_ev.type, raw_ev.code, raw_ev.value):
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
                if self.grab:
                    try:
                        dev.ungrab()
                    except OSError:
                        pass
                try:
                    dev.close()
                except OSError:
                    pass
