"""Transparent Always-on-Top Waydroid Overlay Window (Edit Mode & Click-Through HUD Mode)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from waypad.config import Profile
from waypad.engine import EngineSnapshot
from waypad.gui.canvas import MappingCanvas


class WaydroidOverlayWindow(QWidget):
    """Floating transparent overlay that sits directly over the Waydroid window.

    - Edit Mode: drag buttons directly onto the live game HUD and save immediately.
    - Play HUD Mode: switches to click-through (WindowTransparentForInput) with reduced opacity
      so live button hints and skill-aim vectors stay visible without blocking input.
    """

    save_requested = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, profile: Profile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile = profile
        self._click_through = False

        self.setWindowTitle("WayPad MOBA — Overlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )

        # Match screen or configured Waydroid viewport geometry
        vp = profile.viewport
        screen = QGuiApplication.primaryScreen()
        if vp.width > 0 and vp.height > 0:
            self.setGeometry(vp.offset_x, vp.offset_y, vp.width, vp.height)
        elif screen is not None:
            self.setGeometry(screen.geometry())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Floating top control pill (visible in Edit Mode)
        self.toolbar_bar = QWidget(self)
        self.toolbar_bar.setStyleSheet(
            """
            QWidget {
                background: rgba(15, 23, 42, 225);
                border-bottom: 1px solid rgba(56, 189, 248, 120);
                color: #f8fafc;
            }
            QPushButton {
                background: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 5px 12px;
                font-weight: 600;
            }
            QPushButton:hover { background: #334155; }
            QPushButton#saveBtn { background: #0284c7; border-color: #38bdf8; }
            QPushButton#saveBtn:hover { background: #0369a1; }
            QPushButton#playBtn { background: #16a34a; border-color: #4ade80; }
            QPushButton#closeBtn { background: #dc2626; border-color: #f87171; }
            """
        )
        tb_layout = QHBoxLayout(self.toolbar_bar)
        tb_layout.setContentsMargins(14, 6, 14, 6)

        self.hint_label = QLabel(
            "Overlay Chỉnh Phím (ShootingPlus Mode): Kéo thả nút đúng vị trí trên Waydroid • Cuộn chuột để chỉnh bán kính xoay chiêu"
        )
        tb_layout.addWidget(self.hint_label)
        tb_layout.addStretch(1)

        btn_save = QPushButton("💾 Lưu Profile")
        btn_save.setObjectName("saveBtn")
        btn_save.clicked.connect(self.save_requested.emit)
        tb_layout.addWidget(btn_save)

        btn_play = QPushButton("🎮 Chế độ Chơi (Xuyên chuột)")
        btn_play.setObjectName("playBtn")
        btn_play.clicked.connect(lambda: self.set_click_through(True))
        tb_layout.addWidget(btn_play)

        btn_close = QPushButton("✕ Đóng Overlay")
        btn_close.setObjectName("closeBtn")
        btn_close.clicked.connect(self.close)
        tb_layout.addWidget(btn_close)

        root.addWidget(self.toolbar_bar)

        self.canvas = MappingCanvas(profile, transparent_mode=True, parent=self)
        root.addWidget(self.canvas, 1)

    def set_profile(self, profile: Profile) -> None:
        self.profile = profile
        self.canvas.set_profile(profile)

    def set_snapshot(self, snapshot: EngineSnapshot) -> None:
        self.canvas.set_snapshot(snapshot)

    def set_click_through(self, enabled: bool) -> None:
        self._click_through = enabled
        self.canvas.edit_mode = not enabled
        self.canvas.hud_opacity = self.profile.gamepad.overlay_opacity if enabled else 1.0
        self.toolbar_bar.setVisible(not enabled)

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        if enabled:
            flags |= (
                Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setWindowFlags(flags)
        self.show()
        self.canvas.update()

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
