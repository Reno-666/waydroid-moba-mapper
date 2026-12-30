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

    # Digital L2/R2 should work on D-Input controller (emits UI trigger bar + button press/release)
    evs_l2 = dec.decode(e.EV_KEY, e.BTN_TL2, 1)
    assert any(ev.kind == "trigger" and ev.button == "L2" and ev.value == 1.0 for ev in evs_l2)
    assert any(ev.kind == "button" and ev.button == "L2" and ev.pressed for ev in evs_l2)

    evs_l2_up = dec.decode(e.EV_KEY, e.BTN_TL2, 0)
    assert any(ev.kind == "trigger" and ev.button == "L2" and ev.value == 0.0 for ev in evs_l2_up)
    assert any(ev.kind == "button" and ev.button == "L2" and not ev.pressed for ev in evs_l2_up)


def test_dpad_hat_decoding() -> None:
    dec = GamepadEventDecoder(_xbox_axes())
    evs = dec.decode(e.EV_ABS, e.ABS_HAT0X, -1)
    assert any(ev.button == "DPAD_LEFT" and ev.pressed for ev in evs)
    evs = dec.decode(e.EV_ABS, e.ABS_HAT0X, 0)
    assert any(ev.button == "DPAD_LEFT" and not ev.pressed for ev in evs)


def test_xbox_bluetooth_brake_gas_does_not_conflict_with_btn_tl2() -> None:
    """Xbox BT (hid-microsoft): RS on ABS_Z/ABS_RZ, triggers on ABS_BRAKE/ABS_GAS + BTN_TL2/TR2."""
    xbox_bt_axes = {
        e.ABS_X: AxisRange(0, 65535, rest_val=32768),
        e.ABS_Y: AxisRange(0, 65535, rest_val=32768),
        e.ABS_Z: AxisRange(0, 65535, rest_val=32768),   # Right stick X
        e.ABS_RZ: AxisRange(0, 65535, rest_val=32768),  # Right stick Y
        e.ABS_BRAKE: AxisRange(0, 1023, rest_val=0),    # L2 analog
        e.ABS_GAS: AxisRange(0, 1023, rest_val=0),      # R2 analog
    }
    dec = GamepadEventDecoder(xbox_bt_axes, has_rx_ry=False, has_analog_triggers=True)
    assert dec.use_z_as_right_stick is True
    assert dec.l2_source == "ABS_BRAKE"
    assert dec.r2_source == "ABS_GAS"

    # Digital BTN_TL2 must be ignored so it never fights ABS_BRAKE and causes instant skill release!
    assert dec.decode(e.EV_KEY, e.BTN_TL2, 1) == []
    # Analog ABS_BRAKE engages L2 cleanly and holds it
    evs = dec.decode(e.EV_ABS, e.ABS_BRAKE, 800)
    assert any(ev.kind == "button" and ev.button == "L2" and ev.pressed for ev in evs)
    # Digital release while analog is still pulled must NOT prematurely release!
    assert dec.decode(e.EV_KEY, e.BTN_TL2, 0) == []


def test_signed_zero_resting_trigger_does_not_stick_pressed() -> None:
    axes = _xbox_axes()
    axes[e.ABS_Z] = AxisRange(-32768, 32767, rest_val=0)
    dec = GamepadEventDecoder(axes, has_rx_ry=True, has_analog_triggers=True)
    evs = dec.decode(e.EV_ABS, e.ABS_Z, 0)
    assert all(ev.kind != "button" for ev in evs)
    assert dec.l2_val == 0.0


def test_decode_batch_coalesces_sticks_and_preserves_button_edges() -> None:
    from types import SimpleNamespace

    dec = GamepadEventDecoder(_xbox_axes(), has_rx_ry=True, has_analog_triggers=True)
    raw = [
        SimpleNamespace(type=e.EV_ABS, code=e.ABS_X, value=16000),
        SimpleNamespace(type=e.EV_ABS, code=e.ABS_Y, value=-24000),
        SimpleNamespace(type=e.EV_SYN, code=e.SYN_REPORT, value=0),
        SimpleNamespace(type=e.EV_ABS, code=e.ABS_RX, value=20000),
        SimpleNamespace(type=e.EV_ABS, code=e.ABS_RY, value=10000),
        SimpleNamespace(type=e.EV_KEY, code=e.BTN_TL, value=1),
        SimpleNamespace(type=e.EV_SYN, code=e.SYN_REPORT, value=0),
    ]
    evs = dec.decode_batch(raw)
    # 1 coalesced LS move + 1 coalesced RS move + 1 L1 press = 3 events instead of 5!
    assert len(evs) == 3
    assert evs[0].kind == "left_stick" and evs[0].x > 0.4 and evs[0].y < -0.7
    assert evs[1].kind == "right_stick" and evs[1].x > 0.5 and evs[1].y > 0.2
    assert evs[2].kind == "button" and evs[2].button == "L1" and evs[2].pressed


