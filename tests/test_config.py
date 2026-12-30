"""Tests for profile models, presets, JSON persistence, and viewport math."""

from __future__ import annotations

from pathlib import Path

from waypad.config import (
    DEFAULT_PROFILES_DIR,
    ButtonMapping,
    Profile,
    ViewportConfig,
    create_default_lien_quan_profile,
)


def test_norm_to_uinput_fullscreen_and_windowed() -> None:
    vp = ViewportConfig(desktop_width=1920, desktop_height=1080, offset_x=0, offset_y=0, width=1920, height=1080)
    assert vp.norm_to_uinput(0.0, 0.0, 32767) == (0, 0)
    assert vp.norm_to_uinput(1.0, 1.0, 32767) == (32767, 32767)
    ux, uy = vp.norm_to_uinput(0.5, 0.5, 32767)
    assert abs(ux - 16384) <= 1
    assert abs(uy - 16384) <= 1

    # Windowed on right monitor of dual-1080p desktop (3840x1080)
    vp2 = ViewportConfig(desktop_width=3840, desktop_height=1080, offset_x=1920, offset_y=0, width=1920, height=1080)
    ux2, uy2 = vp2.norm_to_uinput(0.0, 0.5, 32767)
    assert abs(ux2 - 16384) <= 1
    assert abs(uy2 - 16384) <= 1


def test_offset_by_radius_preserves_screen_circle_aspect() -> None:
    vp = ViewportConfig(desktop_width=1920, desktop_height=1080, width=1920, height=1080)
    # 16:9 aspect ratio -> same radius in pixels horizontally and vertically
    tx_right, ty_right = vp.offset_by_radius(0.5, 0.5, 1.0, 0.0, 0.2)
    tx_down, ty_down = vp.offset_by_radius(0.5, 0.5, 0.0, 1.0, 0.2)
    dx_px = (tx_right - 0.5) * vp.width
    dy_px = (ty_down - 0.5) * vp.height
    assert abs(dx_px - dy_px) < 1e-6


def test_profile_save_and_load_roundtrip(tmp_path: Path) -> None:
    prof = create_default_lien_quan_profile()
    prof.set_mapping(ButtonMapping(button="R3", label="Ping", action="tap", x=0.95, y=0.25))
    out = prof.save(tmp_path / "custom.json")
    loaded = Profile.load(out)
    assert loaded.name == prof.name
    assert loaded.get_mapping("L1") is not None
    assert loaded.get_mapping("L1").action == "skill_aim"
    assert loaded.get_mapping("R3") is not None
    assert loaded.get_mapping("R3").label == "Ping"


def test_all_bundled_presets_load_validly() -> None:
    preset_files = sorted(DEFAULT_PROFILES_DIR.glob("*.json"))
    assert len(preset_files) >= 3
    for pf in preset_files:
        p = Profile.load(pf)
        assert p.name
        assert p.joystick.enabled
        # Every MOBA preset must configure L1, L2, R1, R2 as skill_aim and B as cancel
        for btn in ("L1", "L2", "R1", "R2"):
            m = p.get_mapping(btn)
            assert m is not None, f"{pf.name} missing {btn}"
            assert m.action == "skill_aim", f"{pf.name} {btn} should be skill_aim"
        cancel = p.get_mapping("B")
        assert cancel is not None and cancel.action == "cancel"
