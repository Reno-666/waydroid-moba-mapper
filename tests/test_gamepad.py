"""Tests for evdev GamepadEventDecoder across Xbox, DualShock/DualSense, and D-Input controllers."""

from __future__ import annotations

from evdev import ecodes as e

from waypad.config import GamepadSettings
from waypad.gamepad import AxisRange, GamepadEventDecoder


def _xbox_axes() -> dict[int, AxisRange]:
    return {
        e.ABS_X: AxisRange(-32768, 32767),
        e.ABS_Y: AxisRange(-32768, 32767),
        e.ABS_RX: AxisRange(-32768, 32767),
        e.ABS_RY: AxisRange(-32768, 32767),
        e.ABS_Z: AxisRange(0, 1023),
        e.ABS_RZ: AxisRange(0, 1023),
    }


def test_analog_trigger_hysteresis_and_ps4_dedup() -> None:
    settings = GamepadSettings(trigger_press_threshold=0.45, trigger_release_threshold=0.20)
    dec = GamepadEventDecoder(_xbox_axes(), settings=settings, has_rx_ry=True, has_analog_triggers=True)

    # DualShock digital BTN_TL2 should be ignored because ABS_Z analog trigger is present
    assert dec.decode(e.EV_KEY, e.BTN_TL2, 1) == []

    # Pull L2 to 30% -> trigger event only, not yet pressed
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 307)
    assert any(ev.kind == "trigger" and ev.button == "L2" for ev in evs)
    assert not any(ev.kind == "button" for ev in evs)

    # Pull L2 past 45% -> pressed=True
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 600)
    assert any(ev.kind == "button" and ev.button == "L2" and ev.pressed for ev in evs)

    # Drop to 30% (still above 20% release threshold -> stays held!)
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 307)
    assert not any(ev.kind == "button" for ev in evs)

    # Drop below 20% -> pressed=False
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 100)
    assert any(ev.kind == "button" and ev.button == "L2" and not ev.pressed for ev in evs)


def test_dinput_right_stick_on_z_rz() -> None:
    dinput_axes = {
        e.ABS_X: AxisRange(0, 255),
        e.ABS_Y: AxisRange(0, 255),
        e.ABS_Z: AxisRange(0, 255),
        e.ABS_RZ: AxisRange(0, 255),
    }
    dec = GamepadEventDecoder(dinput_axes, has_rx_ry=False, has_analog_triggers=False)
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 255)
    assert len(evs) == 1
    assert evs[0].kind == "right_stick"
    assert evs[0].x > 0.99

    # Digital L2/R2 should work on D-Input controller
    evs_l2 = dec.decode(e.EV_KEY, e.BTN_TL2, 1)
    assert len(evs_l2) == 1 and evs_l2[0].button == "L2" and evs_l2[0].pressed


def test_dpad_hat_decoding() -> None:
    dec = GamepadEventDecoder(_xbox_axes())
    evs = dec.decode(e.EV_ABS, e.ABS_HAT0X, -1)
    assert any(ev.button == "DPAD_LEFT" and ev.pressed for ev in evs)
    evs = dec.decode(e.EV_ABS, e.ABS_HAT0X, 0)
    assert any(ev.button == "DPAD_LEFT" and not ev.pressed for ev in evs)
