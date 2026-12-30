"""Headless PyQt6 verification for MainWindow, MappingCanvas, and WaydroidOverlayWindow."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from waypad.config import DEFAULT_PROFILES_DIR
from waypad.gui.main_window import MainWindow
from waypad.gui.overlay import WaydroidOverlayWindow


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_main_window_renders_and_runs_demo(tmp_path: Path) -> None:
    app = _get_app()
    preset = DEFAULT_PROFILES_DIR / "lien_quan_mobile.json"
    win = MainWindow(initial_profile_path=preset)
    win.show()
    app.processEvents()

    # Toggle demo mode and advance several animation frames so live aim vector & touch points render
    win._toggle_demo()
    for _ in range(45):
        win._on_ui_tick()
    app.processEvents()

    snap = win.canvas.snapshot
    assert snap.active_skill_button is not None
    assert len(snap.touches) >= 2

    # Grab offscreen render to verify painting succeeds with non-empty image
    pix = win.grab()
    assert not pix.isNull()
    assert pix.width() >= 1000 and pix.height() >= 600
    out_png = tmp_path / "render.png"
    assert pix.save(str(out_png))
    assert out_png.stat().st_size > 10_000

    # Open and toggle transparent overlay click-through mode
    overlay = WaydroidOverlayWindow(win.profile)
    overlay.show()
    overlay.set_snapshot(snap)
    app.processEvents()
    overlay.set_click_through(True)
    app.processEvents()
    overlay.close()

    win._toggle_demo()
    win.close()
    app.processEvents()
