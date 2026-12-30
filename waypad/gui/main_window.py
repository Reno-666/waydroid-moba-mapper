"""Main ShootingPlus V3-style Studio window for WayPad MOBA."""

from __future__ import annotations

import math
import os
import sys
import threading
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from waypad import __app_name__, __version__
from waypad.__main__ import update_from_github
from waypad.config import (
    LOGICAL_BUTTONS,
    USER_PROFILES_DIR,
    ButtonMapping,
    Profile,
    create_default_lien_quan_profile,
    discover_profiles,
)
from waypad.engine import EngineSnapshot, MobaMapperEngine
from waypad.gamepad import GamepadEvent, GamepadInfo, GamepadReaderThread, list_gamepads
from waypad.gui.canvas import MappingCanvas, NodeKind
from waypad.gui.overlay import WaydroidOverlayWindow
from waypad.gui.wayland_hud import WaylandLayerHud, WaylandLayerShellUnsupported
from waypad.uinput_touch import BaseTouchBackend, MockTouchDevice, UInputTouchDevice
from waypad.waydroid_touch import WaydroidDirectTouchDevice

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0b1120;
    color: #e2e8f0;
    font-family: "Inter", "Noto Sans", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#topBar {
    background-color: #0f172a;
    border-bottom: 1px solid #1e293b;
}
QTabWidget::pane {
    border: 1px solid #1e293b;
    border-radius: 8px;
    background: #0f172a;
}
QTabBar::tab {
    background: #111827;
    color: #94a3b8;
    padding: 8px 12px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #1e293b;
    color: #38bdf8;
    border-bottom: 2px solid #38bdf8;
}
QGroupBox {
    border: 1px solid #1e293b;
    border-radius: 8px;
    margin-top: 12px;
    padding: 10px 8px 8px 8px;
    font-weight: 600;
    color: #93c5fd;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #1e293b;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 24px;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #38bdf8;
}
QPushButton {
    background-color: #1e293b;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #334155;
    border-color: #475569;
}
QPushButton#primaryStart {
    background-color: #16a34a;
    border-color: #22c55e;
    color: #ffffff;
    padding: 7px 18px;
}
QPushButton#primaryStart:hover { background-color: #15803d; }
QPushButton#primaryStop {
    background-color: #dc2626;
    border-color: #ef4444;
    color: #ffffff;
    padding: 7px 18px;
}
QPushButton#primaryStop:hover { background-color: #b91c1c; }
QPushButton#accentBtn {
    background-color: #0284c7;
    border-color: #38bdf8;
    color: #ffffff;
}
QPushButton#accentBtn:hover { background-color: #0369a1; }
QPushButton#dangerBtn {
    background-color: #7f1d1d;
    border-color: #ef4444;
    color: #fecaca;
}
QPushButton#dangerBtn:hover { background-color: #991b1b; }
QProgressBar {
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 5px;
    text-align: center;
    color: #f8fafc;
    height: 16px;
}
QProgressBar::chunk {
    background: #a855f7;
    border-radius: 4px;
}
QCheckBox {
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #475569;
    background: #1e293b;
}
QCheckBox::indicator:checked {
    background: #38bdf8;
    border-color: #7dd3fc;
}
QStatusBar {
    background: #0f172a;
    border-top: 1px solid #1e293b;
    color: #94a3b8;
}
"""


class StickRadarWidget(QWidget):
    """Compact dual-stick radar for live LS & RS telemetry in the inspector."""

    def __init__(self, title: str, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        self.color = QColor(color)
        self.sx = 0.0
        self.sy = 0.0
        self.setFixedSize(116, 132)

    def set_xy(self, x: float, y: float) -> None:
        self.sx = max(-1.0, min(1.0, x))
        self.sy = max(-1.0, min(1.0, y))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, 56.0
        r = 44.0

        p.setBrush(QBrush(QColor("#111827")))
        p.setPen(QPen(QColor("#334155"), 1.6))
        p.drawEllipse(QPointF(cx, cy), r, r)

        p.setPen(QPen(QColor(148, 163, 184, 65), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))

        kx = cx + self.sx * (r - 8.0)
        ky = cy + self.sy * (r - 8.0)
        p.setPen(QPen(self.color, 2.0))
        p.drawLine(QPointF(cx, cy), QPointF(kx, ky))
        p.setBrush(QBrush(self.color))
        p.drawEllipse(QPointF(kx, ky), 7.5, 7.5)

        p.setPen(QColor("#cbd5e1"))
        p.setFont(QFont("Sans Serif", 8, QFont.Weight.Bold))
        p.drawText(
            QRectF(0, 104, self.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            f"{self.title}\n({self.sx:+.2f}, {self.sy:+.2f})",
        )
        p.end()


class MainWindow(QMainWindow):
    """WayPad MOBA Studio window."""

    _gamepad_error_signal = pyqtSignal(str)
    _connect_ok_signal = pyqtSignal(object, str, str)   # (backend, backend_label, device_path)
    _connect_err_signal = pyqtSignal(str, str, str)     # (backend_mode, device_path, error_msg)
    _backend_disconnect_signal = pyqtSignal(str)
    _update_done_signal = pyqtSignal(bool, str)

    def __init__(self, initial_profile_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"{__app_name__} v{__version__} — Waydroid MOBA Gamepad Mapper")
        self.resize(1280, 780)
        self.setStyleSheet(DARK_STYLESHEET)

        self._profiles: list[tuple[str, Path]] = discover_profiles()
        self._current_profile_path: Path | None = initial_profile_path
        if initial_profile_path and initial_profile_path.is_file():
            self.profile = Profile.load(initial_profile_path)
        elif self._profiles:
            self._current_profile_path = self._profiles[0][1]
            self.profile = Profile.load(self._current_profile_path)
        else:
            self.profile = create_default_lien_quan_profile()

        # Runtime engine / hardware state
        self._gamepads: list[GamepadInfo] = []
        self._running = False
        self._connecting = False
        self._updating_repo = False
        self._closing = False
        self._touch_backend: BaseTouchBackend | None = None
        self._engine: MobaMapperEngine | None = None
        self._reader: GamepadReaderThread | None = None
        self._overlay: WaydroidOverlayWindow | None = None
        self._wayland_hud: WaylandLayerHud | None = None
        self._updating_ui = False
        self._alert_callback = None

        # Interactive built-in Demo Animation state (allows testing L1+RS aim visually without hardware!)
        self._demo_active = False
        self._demo_phase = 0.0
        self._demo_touch: MockTouchDevice | None = None
        self._demo_engine: MobaMapperEngine | None = None

        queued = Qt.ConnectionType.QueuedConnection
        self._gamepad_error_signal.connect(self._on_gamepad_error, queued)
        self._connect_ok_signal.connect(self._on_connect_ok, queued)
        self._connect_err_signal.connect(self._on_connect_err, queued)
        self._backend_disconnect_signal.connect(self._on_backend_disconnect, queued)
        self._update_done_signal.connect(self._on_update_done, queued)

        self._build_ui()
        self._refresh_devices()
        self._populate_profile_combo()
        self._sync_inspector_from_profile()
        self._select_default_node()

        # 60 FPS UI telemetry & demo timer
        self._ui_timer = QTimer(self)
        self._ui_timer.timeout.connect(self._on_ui_tick)
        self._ui_timer.start(16)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- Top Bar ----
        top_bar = QWidget(self)
        top_bar.setObjectName("topBar")
        top_bar.setStyleSheet("background-color: #0f172a; border-bottom: 1px solid #1e293b;")
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(12, 10, 12, 10)
        tb.setSpacing(8)

        title = QLabel(f"🎮 WayPad MOBA")
        title.setStyleSheet("font-size: 15px; font-weight: 800; color: #38bdf8; border: none;")
        tb.addWidget(title)

        tb.addWidget(QLabel("Tay cầm:"))
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(175)
        tb.addWidget(self.device_combo)

        btn_rescan = QPushButton("↻")
        btn_rescan.setAccessibleName("Quét lại tay cầm")
        btn_rescan.setToolTip("Quét lại tay cầm đang kết nối")
        btn_rescan.setFixedSize(32, 32)
        btn_rescan.setStyleSheet("padding: 0px; font-size: 15px;")
        btn_rescan.clicked.connect(self._refresh_devices)
        tb.addWidget(btn_rescan)

        tb.addSpacing(4)
        tb.addWidget(QLabel("Profile:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(165)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        tb.addWidget(self.profile_combo)

        btn_save = QPushButton("💾 Lưu")
        btn_save.clicked.connect(self._save_profile)
        tb.addWidget(btn_save)

        btn_save_as = QPushButton("Lưu mới")
        btn_save_as.clicked.connect(self._save_profile_as)
        tb.addWidget(btn_save_as)

        tb.addStretch(1)

        btn_bg = QPushButton("🖼 Ảnh nền")
        btn_bg.setToolTip("Nạp ảnh chụp màn hình game (Liên Quân / Tốc Chiến / MLBB) để căn tọa độ chuẩn từng pixel")
        btn_bg.clicked.connect(self._choose_background)
        tb.addWidget(btn_bg)

        self.btn_demo = QPushButton("▶ Demo")
        self.btn_demo.setToolTip("Chạy mô phỏng L1/R2 + Analog Phải xoay chiêu trực tiếp trên màn hình")
        self.btn_demo.clicked.connect(self._toggle_demo)
        tb.addWidget(self.btn_demo)

        self.btn_update = QPushButton("⬇ Cập nhật")
        self.btn_update.setToolTip("Tự động tải bản sửa lỗi mới nhất từ GitHub (git pull)")
        self.btn_update.clicked.connect(self._run_github_update)
        tb.addWidget(self.btn_update)

        self.btn_overlay = QPushButton("👁 Hiện nút")
        self.btn_overlay.setObjectName("accentBtn")
        self.btn_overlay.setToolTip("Hiện/ẩn các nút L1/L2/R1/R2/A/B/X/Y xuyên chuột ngay trên màn hình game Waydroid")
        self.btn_overlay.clicked.connect(self._toggle_play_hud)
        tb.addWidget(self.btn_overlay)

        self.btn_start = QPushButton("▶ BẮT ĐẦU MAP")
        self.btn_start.setObjectName("primaryStart")
        self.btn_start.clicked.connect(self._toggle_mapper)
        tb.addWidget(self.btn_start)

        outer.addWidget(top_bar)

        # ---- Persistent Dismissible Inline Alert Banner (errors / update feedback) ----
        self.alert_bar = QFrame(self)
        self.alert_bar.setVisible(False)
        ab = QHBoxLayout(self.alert_bar)
        ab.setContentsMargins(14, 7, 14, 7)
        ab.setSpacing(10)

        self.alert_label = QLabel("")
        self.alert_label.setWordWrap(True)
        self.alert_label.setStyleSheet("background: transparent; border: none; font-weight: 600;")
        ab.addWidget(self.alert_label, 1)

        self.alert_action_btn = QPushButton("")
        self.alert_action_btn.setVisible(False)
        self.alert_action_btn.clicked.connect(self._on_alert_action)
        ab.addWidget(self.alert_action_btn)

        btn_alert_close = QPushButton("✕")
        btn_alert_close.setAccessibleName("Đóng thông báo")
        btn_alert_close.setFixedSize(32, 32)
        btn_alert_close.setStyleSheet("padding: 0px; font-weight: 700;")
        btn_alert_close.clicked.connect(self._hide_alert)
        ab.addWidget(btn_alert_close)

        outer.addWidget(self.alert_bar)

        # ---- Main Split View (Canvas left, Inspector right) ----
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        # Left side: Canvas + quick legend bar
        left_wrap = QWidget()
        left_lay = QVBoxLayout(left_wrap)
        left_lay.setContentsMargins(8, 8, 4, 8)
        left_lay.setSpacing(6)

        self.canvas = MappingCanvas(self.profile, transparent_mode=False, parent=self)
        self.canvas.selection_changed.connect(self._on_canvas_selection)
        self.canvas.profile_modified.connect(self._sync_inspector_from_profile)
        left_lay.addWidget(self.canvas, 1)

        hint_bar = QLabel(
            "💡 Mẹo: Kéo thả các vòng tròn để chỉnh vị trí nút • Cuộn chuột để chỉnh bán kính xoay chiêu / joystick • "
            "L1/L2/R1/R2 giữ chiêu + Analog Phải (RS) xoay hướng + Thả để tung chiêu • Bấm B để kéo vào vùng HỦY CHIÊU."
        )
        hint_bar.setWordWrap(True)
        hint_bar.setStyleSheet(
            "background: #0f172a; color: #94a3b8; padding: 7px 12px; border: 1px solid #1e293b; border-radius: 6px; font-size: 12px;"
        )
        left_lay.addWidget(hint_bar)

        splitter.addWidget(left_wrap)

        # Right side: Inspector Tabs
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(370)
        self.tabs.setMaximumWidth(440)
        self.tabs.addTab(self._build_button_tab(), "🎯 Phím")
        self.tabs.addTab(self._build_sticks_screen_tab(), "🕹 Analog")
        self.tabs.addTab(self._build_telemetry_tab(), "📡 Test")
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([960, 400])

        # Status bar
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("Sẵn sàng • Chọn tay cầm và bấm BẮT ĐẦU MAP (hoặc bấm Demo Ngắm Chiêu để xem thử).")

    def _build_button_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(10, 10, 10, 10)

        # Quick add / remove row
        row = QHBoxLayout()
        btn_add = QPushButton("+ Thêm nút mới")
        btn_add.setObjectName("accentBtn")
        btn_add.clicked.connect(self._add_new_button)
        row.addWidget(btn_add)

        self.btn_delete_node = QPushButton("🗑 Xóa nút")
        self.btn_delete_node.setObjectName("dangerBtn")
        self.btn_delete_node.clicked.connect(self._delete_selected_button)
        row.addWidget(self.btn_delete_node)
        lay.addLayout(row)

        # Selected node form
        self.node_group = QGroupBox("Thuộc tính nút đang chọn")
        form = QFormLayout(self.node_group)

        self.node_title_label = QLabel("L1")
        self.node_title_label.setStyleSheet("font-weight: 800; color: #38bdf8; font-size: 14px;")
        form.addRow("Nút:", self.node_title_label)

        self.edit_label = QLineEdit()
        self.edit_label.textChanged.connect(self._apply_button_inspector)
        form.addRow("Tên hiển thị:", self.edit_label)

        self.combo_action = QComboBox()
        self.combo_action.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_action.setMinimumContentsLength(14)
        self.combo_action.addItem("Giữ + Xoay RS (skill_aim)", "skill_aim")
        self.combo_action.addItem("Chạm / Giữ (tap)", "tap")
        self.combo_action.addItem("Hủy chiêu (cancel)", "cancel")
        self.combo_action.addItem("Bấm liên tục (turbo)", "turbo_tap")
        self.combo_action.currentIndexChanged.connect(self._apply_button_inspector)
        form.addRow("Kiểu thao tác:", self.combo_action)

        self.spin_x = QDoubleSpinBox()
        self.spin_x.setRange(0.0, 1.0)
        self.spin_x.setSingleStep(0.005)
        self.spin_x.setDecimals(4)
        self.spin_x.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Tọa độ X (0–1):", self.spin_x)

        self.spin_y = QDoubleSpinBox()
        self.spin_y.setRange(0.0, 1.0)
        self.spin_y.setSingleStep(0.005)
        self.spin_y.setDecimals(4)
        self.spin_y.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Tọa độ Y (0–1):", self.spin_y)

        self.spin_aim_radius = QDoubleSpinBox()
        self.spin_aim_radius.setRange(0.05, 0.45)
        self.spin_aim_radius.setSingleStep(0.01)
        self.spin_aim_radius.setDecimals(3)
        self.spin_aim_radius.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Bán kính xoay:", self.spin_aim_radius)

        self.spin_aim_dz = QDoubleSpinBox()
        self.spin_aim_dz.setRange(0.02, 0.60)
        self.spin_aim_dz.setSingleStep(0.02)
        self.spin_aim_dz.setDecimals(2)
        self.spin_aim_dz.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Deadzone RS:", self.spin_aim_dz)

        self.spin_aim_delay = QSpinBox()
        self.spin_aim_delay.setRange(0, 80)
        self.spin_aim_delay.setSuffix(" ms")
        self.spin_aim_delay.setToolTip("Độ trễ nhỏ sau khi chạm nút chiêu trước khi kéo hướng (giúp game MOBA nhận kéo mượt 100%)")
        self.spin_aim_delay.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Độ trễ kéo:", self.spin_aim_delay)

        self.spin_turbo_hz = QDoubleSpinBox()
        self.spin_turbo_hz.setRange(1.0, 25.0)
        self.spin_turbo_hz.setSingleStep(1.0)
        self.spin_turbo_hz.setSuffix(" lần/s")
        self.spin_turbo_hz.valueChanged.connect(self._apply_button_inspector)
        form.addRow("Tốc độ Turbo:", self.spin_turbo_hz)

        self.chk_invert_y = QCheckBox("Đảo ngược trục dọc (Invert Y)")
        self.chk_invert_y.toggled.connect(self._apply_button_inspector)
        form.addRow(self.chk_invert_y)

        self.chk_keep_aim = QCheckBox("Giữ hướng ngắm cuối khi nhả RS")
        self.chk_keep_aim.setToolTip("Nếu bật, khi Analog Phải tự bật về giữa ngay trước lúc thả chiêu sẽ giữ nguyên hướng ngắm cuối")
        self.chk_keep_aim.toggled.connect(self._apply_button_inspector)
        form.addRow(self.chk_keep_aim)

        lay.addWidget(self.node_group)

        # Quick select list of buttons in profile
        quick_box = QGroupBox("Chọn nhanh nút trong Profile")
        self.quick_buttons_layout = QVBoxLayout(quick_box)
        self.combo_quick_select = QComboBox()
        self.combo_quick_select.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_quick_select.setMinimumContentsLength(16)
        self.combo_quick_select.currentIndexChanged.connect(self._on_quick_select)
        self.quick_buttons_layout.addWidget(self.combo_quick_select)
        lay.addWidget(quick_box)

        lay.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _build_sticks_screen_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(10, 10, 10, 10)

        # Backend & Grab Group (MOST IMPORTANT for Waydroid multi-touch!)
        backend_group = QGroupBox("Chế độ Cảm ứng Waydroid && Tay cầm")
        bf = QFormLayout(backend_group)

        self.combo_backend = QComboBox()
        self.combo_backend.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_backend.setMinimumContentsLength(16)
        self.combo_backend.addItem("Waydroid Direct (Đa điểm chuẩn 100%)", "waydroid")
        self.combo_backend.addItem("Linux uinput (Wayland Virtual Touch)", "uinput")
        self.combo_backend.setToolTip(
            "Waydroid Direct bơm thẳng vào /dev/input/wl_touch_events trong container Waydroid "
            "— khắc phục hoàn toàn lỗi ngắt di chuyển / mất đa điểm của compositor!"
        )
        self.combo_backend.currentIndexChanged.connect(self._apply_global_settings)
        bf.addRow("Backend:", self.combo_backend)

        self.chk_grab = QCheckBox("Khóa độc quyền tay cầm (chặn Steam/Desktop)")
        self.chk_grab.setToolTip("Dùng EVIOCGRAB để Steam/Waydroid không tự nhấn chuột hoặc phím khi bạn bấm L1/L2/R1/R2")
        self.chk_grab.toggled.connect(self._apply_global_settings)
        bf.addRow(self.chk_grab)
        lay.addWidget(backend_group)

        # Left Stick Group
        joy_group = QGroupBox("Analog Trái (LS — Di chuyển)")
        jf = QFormLayout(joy_group)

        self.chk_joy_enabled = QCheckBox("Bật di chuyển bằng Analog Trái")
        self.chk_joy_enabled.toggled.connect(self._apply_global_settings)
        jf.addRow(self.chk_joy_enabled)

        self.spin_joy_r = QDoubleSpinBox()
        self.spin_joy_r.setRange(0.05, 0.35)
        self.spin_joy_r.setSingleStep(0.01)
        self.spin_joy_r.setDecimals(3)
        self.spin_joy_r.valueChanged.connect(self._apply_global_settings)
        jf.addRow("Bán kính vòng kéo:", self.spin_joy_r)

        self.spin_joy_dz = QDoubleSpinBox()
        self.spin_joy_dz.setRange(0.02, 0.50)
        self.spin_joy_dz.setSingleStep(0.02)
        self.spin_joy_dz.setDecimals(2)
        self.spin_joy_dz.valueChanged.connect(self._apply_global_settings)
        jf.addRow("Deadzone LS:", self.spin_joy_dz)

        self.chk_joy_center = QCheckBox("Chạm tâm trước khi kéo (Joystick nổi)")
        self.chk_joy_center.toggled.connect(self._apply_global_settings)
        jf.addRow(self.chk_joy_center)
        lay.addWidget(joy_group)

        # Camera Pan + Cancel Zone
        cam_group = QGroupBox("Analog Phải && Hủy chiêu")
        cf = QFormLayout(cam_group)

        self.chk_cam_pan = QCheckBox("Dùng RS liếc bản đồ khi không giữ chiêu")
        self.chk_cam_pan.toggled.connect(self._apply_global_settings)
        cf.addRow(self.chk_cam_pan)

        self.spin_cancel_ms = QSpinBox()
        self.spin_cancel_ms.setRange(0, 120)
        self.spin_cancel_ms.setSuffix(" ms")
        self.spin_cancel_ms.valueChanged.connect(self._apply_global_settings)
        cf.addRow("Thời gian trượt Hủy:", self.spin_cancel_ms)

        self.spin_trig_press = QDoubleSpinBox()
        self.spin_trig_press.setRange(0.10, 0.90)
        self.spin_trig_press.setSingleStep(0.05)
        self.spin_trig_press.valueChanged.connect(self._apply_global_settings)
        cf.addRow("Ngưỡng bấm L2/R2:", self.spin_trig_press)

        self.chk_dinput_rs = QCheckBox("Tay cầm D-Input (RS ở trục Z/RZ)")
        self.chk_dinput_rs.toggled.connect(self._apply_global_settings)
        cf.addRow(self.chk_dinput_rs)
        lay.addWidget(cam_group)

        # Viewport / Waydroid Screen
        vp_group = QGroupBox("Màn hình Waydroid && Overlay")
        vf = QFormLayout(vp_group)

        self.spin_dw = QSpinBox()
        self.spin_dw.setRange(640, 7680)
        self.spin_dw.valueChanged.connect(self._apply_global_settings)
        vf.addRow("Chiều rộng:", self.spin_dw)

        self.spin_dh = QSpinBox()
        self.spin_dh.setRange(360, 4320)
        self.spin_dh.valueChanged.connect(self._apply_global_settings)
        vf.addRow("Chiều cao:", self.spin_dh)

        btn_auto_res = QPushButton("Tự nhận độ phân giải màn hình")
        btn_auto_res.clicked.connect(self._detect_screen_resolution)
        vf.addRow(btn_auto_res)

        self.chk_show_hud = QCheckBox("Tự hiện nút trên màn hình khi chơi")
        self.chk_show_hud.setToolTip("Tự động hiện các vòng phím L1/L2/R1/R2/A/B/X/Y xuyên chuột đè lên game Waydroid khi bấm Bắt đầu")
        self.chk_show_hud.toggled.connect(self._apply_global_settings)
        vf.addRow(self.chk_show_hud)

        self.spin_overlay_alpha = QDoubleSpinBox()
        self.spin_overlay_alpha.setRange(0.15, 1.00)
        self.spin_overlay_alpha.setSingleStep(0.05)
        self.spin_overlay_alpha.valueChanged.connect(self._apply_global_settings)
        vf.addRow("Độ rõ nút HUD:", self.spin_overlay_alpha)

        btn_edit_overlay = QPushButton("🪟 Kéo chỉnh vị trí nút trên game")
        btn_edit_overlay.clicked.connect(self._toggle_edit_overlay)
        vf.addRow(btn_edit_overlay)

        lay.addWidget(vp_group)
        lay.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _build_telemetry_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        sticks_row = QHBoxLayout()
        self.ls_radar = StickRadarWidget("Analog Trái (LS)", "#38bdf8")
        self.rs_radar = StickRadarWidget("Analog Phải (RS)", "#fbbf24")
        sticks_row.addStretch(1)
        sticks_row.addWidget(self.ls_radar)
        sticks_row.addSpacing(12)
        sticks_row.addWidget(self.rs_radar)
        sticks_row.addStretch(1)
        lay.addLayout(sticks_row)

        trig_box = QGroupBox("Cò Analog (Triggers)")
        tf = QFormLayout(trig_box)
        self.bar_l2 = QProgressBar()
        self.bar_l2.setRange(0, 100)
        tf.addRow("L2:", self.bar_l2)
        self.bar_r2 = QProgressBar()
        self.bar_r2.setRange(0, 100)
        tf.addRow("R2:", self.bar_r2)
        lay.addWidget(trig_box)

        state_box = QGroupBox("Trạng thái trực tiếp")
        sf = QFormLayout(state_box)
        self.lbl_pressed = QLabel("Không có")
        self.lbl_pressed.setWordWrap(True)
        self.lbl_pressed.setStyleSheet("color: #4ade80; font-weight: 700;")
        sf.addRow("Nút đang giữ:", self.lbl_pressed)

        self.lbl_active_skill = QLabel("Không có")
        self.lbl_active_skill.setStyleSheet("color: #fbbf24; font-weight: 700;")
        sf.addRow("Chiêu đang ngắm:", self.lbl_active_skill)

        self.lbl_touches = QLabel("0 ngón")
        self.lbl_touches.setWordWrap(True)
        sf.addRow("Multi-Touch:", self.lbl_touches)
        lay.addWidget(state_box)

        log_box = QGroupBox("Nhật ký sự kiện (Live Debug)")
        ll = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet(
            "background: #020617; color: #94a3b8; font-family: monospace; font-size: 11px; border: 1px solid #1e293b;"
        )
        self.log_view.setMinimumHeight(130)
        ll.addWidget(self.log_view)
        lay.addWidget(log_box, 1)
        return w

    # ------------------------------------------------------------------
    # Devices & Profiles
    # ------------------------------------------------------------------
    def _refresh_devices(self) -> None:
        self._gamepads = list_gamepads()
        self.device_combo.clear()
        if not self._gamepads:
            self.device_combo.addItem("Chưa kết nối tay cầm", "")
        else:
            for gp in self._gamepads:
                self.device_combo.addItem(f"{gp.name} ({Path(gp.path).name})", gp.path)

    def _populate_profile_combo(self) -> None:
        self._updating_ui = True
        self.profile_combo.clear()
        self._profiles = discover_profiles()
        selected_idx = 0
        for i, (stem, path) in enumerate(self._profiles):
            try:
                label = Profile.load(path).name
            except Exception:
                label = stem
            self.profile_combo.addItem(label, str(path))
            if self._current_profile_path and path.resolve() == self._current_profile_path.resolve():
                selected_idx = i
        if self.profile_combo.count() == 0:
            self.profile_combo.addItem(self.profile.name, "")
        self.profile_combo.setCurrentIndex(selected_idx)
        self._updating_ui = False

    def _on_profile_selected(self, idx: int) -> None:
        if self._updating_ui or idx < 0:
            return
        path_str = self.profile_combo.itemData(idx)
        if not path_str:
            return
        path = Path(path_str)
        if not path.is_file():
            return
        try:
            self.profile = Profile.load(path)
            self._current_profile_path = path
            self.canvas.set_profile(self.profile)
            if self._overlay:
                self._overlay.set_profile(self.profile)
            if self._wayland_hud and not self._wayland_hud.closed:
                self._wayland_hud.set_profile(self.profile)
            if self._engine:
                self._engine.set_profile(self.profile)
            if self._demo_engine:
                self._demo_engine.set_profile(self.profile)
            self._sync_inspector_from_profile()
            self._select_default_node()
            self.status.showMessage(f"Đã nạp profile: {self.profile.name}")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nạp profile", str(exc))

    def _save_profile(self) -> None:
        if self._current_profile_path is None:
            self._save_profile_as()
            return
        target = self._current_profile_path
        # Save bundled presets into user config dir so repo stays clean if non-writable
        try:
            self.profile.save(target)
        except PermissionError:
            target = USER_PROFILES_DIR / target.name
            self.profile.save(target)
            self._current_profile_path = target
        self.status.showMessage(f"Đã lưu profile vào: {target}")

    def _save_profile_as(self) -> None:
        name, ok = QInputDialog.getText(
            self, "Lưu Profile mới", "Nhập tên Profile (vd: LienQuan_Nakroth):", text=self.profile.name
        )
        if not ok or not name.strip():
            return
        self.profile.name = name.strip()
        slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in name.strip().lower()).strip("_")
        if not slug:
            slug = "custom_profile"
        target = USER_PROFILES_DIR / f"{slug}.json"
        self.profile.save(target)
        self._current_profile_path = target
        self._populate_profile_combo()
        self.status.showMessage(f"Đã tạo profile mới: {target}")

    def _choose_background(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn ảnh chụp màn hình game MOBA",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp)",
        )
        if path:
            if self.canvas.load_background(path):
                self.status.showMessage(f"Đã nạp ảnh nền: {Path(path).name}")

    def _detect_screen_resolution(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.geometry()
        self.profile.viewport.desktop_width = geo.width()
        self.profile.viewport.desktop_height = geo.height()
        self.profile.viewport.width = geo.width()
        self.profile.viewport.height = geo.height()
        self.profile.viewport.offset_x = 0
        self.profile.viewport.offset_y = 0
        self._sync_inspector_from_profile()
        self.canvas.update()
        self.status.showMessage(f"Đã cập nhật độ phân giải màn hình: {geo.width()}x{geo.height()}")

    # ------------------------------------------------------------------
    # Inspector Synchronization
    # ------------------------------------------------------------------
    def _select_default_node(self) -> None:
        if self.profile.get_mapping("L1"):
            self.canvas.select_node("button", "L1")
        elif self.profile.mappings:
            self.canvas.select_node("button", self.profile.mappings[0].button)
        else:
            self.canvas.select_node("joystick", "LS")

    def _on_canvas_selection(self, kind: str, node_id: str) -> None:
        self._sync_inspector_from_profile()

    def _on_quick_select(self, idx: int) -> None:
        if self._updating_ui or idx < 0:
            return
        data = self.combo_quick_select.itemData(idx)
        if not data:
            return
        kind, node_id = data
        self.canvas.select_node(kind, node_id)

    def _sync_inspector_from_profile(self) -> None:
        self._updating_ui = True
        try:
            # Refresh quick-select dropdown
            self.combo_quick_select.clear()
            self.combo_quick_select.addItem("🕹 Analog Trái (LS)", ("joystick", "LS"))
            self.combo_quick_select.addItem("✕ Vùng Hủy Chiêu (CANCEL)", ("cancel_zone", "CANCEL"))
            if self.profile.camera_pan.enabled:
                self.combo_quick_select.addItem("👁 Camera Pan (CAM)", ("camera_pan", "CAM"))
            for m in self.profile.mappings:
                self.combo_quick_select.addItem(f"[{m.button}] {m.label} ({m.action})", ("button", m.button))

            # Highlight current selection in quick-select
            for i in range(self.combo_quick_select.count()):
                if self.combo_quick_select.itemData(i) == (self.canvas.selected_kind, self.canvas.selected_id):
                    self.combo_quick_select.setCurrentIndex(i)
                    break

            # Button inspector
            kind = self.canvas.selected_kind
            node_id = self.canvas.selected_id
            if kind == "button":
                m = self.profile.get_mapping(node_id)
                if m is not None:
                    self.node_group.setEnabled(True)
                    self.btn_delete_node.setEnabled(True)
                    self.node_title_label.setText(f"{m.button}")
                    self.edit_label.setEnabled(True)
                    self.edit_label.setText(m.label)
                    self.combo_action.setEnabled(True)
                    act_idx = self.combo_action.findData(m.action)
                    if act_idx >= 0:
                        self.combo_action.setCurrentIndex(act_idx)
                    self.spin_x.setValue(m.x)
                    self.spin_y.setValue(m.y)
                    is_skill = m.action == "skill_aim"
                    is_turbo = m.action == "turbo_tap"
                    self.spin_aim_radius.setEnabled(is_skill)
                    self.spin_aim_radius.setValue(m.aim_radius)
                    self.spin_aim_dz.setEnabled(is_skill)
                    self.spin_aim_dz.setValue(m.aim_deadzone)
                    self.spin_aim_delay.setEnabled(is_skill)
                    self.spin_aim_delay.setValue(m.aim_start_delay_ms)
                    self.chk_invert_y.setEnabled(is_skill)
                    self.chk_invert_y.setChecked(m.invert_aim_y)
                    self.chk_keep_aim.setEnabled(is_skill)
                    self.chk_keep_aim.setChecked(m.keep_last_aim)
                    self.spin_turbo_hz.setEnabled(is_turbo)
                    self.spin_turbo_hz.setValue(m.turbo_hz)
            elif kind == "joystick":
                self.node_group.setEnabled(True)
                self.btn_delete_node.setEnabled(False)
                self.node_title_label.setText("Analog Trái (LS)")
                self.edit_label.setText("Di chuyển")
                self.edit_label.setEnabled(False)
                self.combo_action.setEnabled(False)
                self.spin_x.setValue(self.profile.joystick.x)
                self.spin_y.setValue(self.profile.joystick.y)
                self.spin_aim_radius.setEnabled(True)
                self.spin_aim_radius.setValue(self.profile.joystick.radius)
                self.spin_aim_dz.setEnabled(False)
                self.spin_aim_delay.setEnabled(False)
                self.spin_turbo_hz.setEnabled(False)
                self.chk_invert_y.setEnabled(False)
                self.chk_keep_aim.setEnabled(False)
            elif kind == "cancel_zone":
                self.node_group.setEnabled(True)
                self.btn_delete_node.setEnabled(False)
                self.node_title_label.setText("Vùng Hủy Chiêu (CANCEL)")
                self.edit_label.setText("Kéo chiêu vào đây để hủy")
                self.edit_label.setEnabled(False)
                self.combo_action.setEnabled(False)
                self.spin_x.setValue(self.profile.cancel_zone.x)
                self.spin_y.setValue(self.profile.cancel_zone.y)
                self.spin_aim_radius.setEnabled(False)
                self.spin_aim_dz.setEnabled(False)
                self.spin_aim_delay.setEnabled(False)
                self.spin_turbo_hz.setEnabled(False)
                self.chk_invert_y.setEnabled(False)
                self.chk_keep_aim.setEnabled(False)
            elif kind == "camera_pan":
                self.node_group.setEnabled(True)
                self.btn_delete_node.setEnabled(False)
                self.node_title_label.setText("Camera Pan (CAM)")
                self.edit_label.setText("Liếc bản đồ bằng RS")
                self.edit_label.setEnabled(False)
                self.combo_action.setEnabled(False)
                self.spin_x.setValue(self.profile.camera_pan.x)
                self.spin_y.setValue(self.profile.camera_pan.y)
                self.spin_aim_radius.setEnabled(True)
                self.spin_aim_radius.setValue(self.profile.camera_pan.radius)
                self.spin_aim_dz.setEnabled(False)
                self.spin_aim_delay.setEnabled(False)
                self.spin_turbo_hz.setEnabled(False)
                self.chk_invert_y.setEnabled(False)
                self.chk_keep_aim.setEnabled(False)

            # Global tab values
            b_idx = self.combo_backend.findData(self.profile.gamepad.touch_backend)
            if b_idx >= 0:
                self.combo_backend.setCurrentIndex(b_idx)
            self.chk_grab.setChecked(self.profile.gamepad.grab_gamepad)
            self.chk_joy_enabled.setChecked(self.profile.joystick.enabled)
            self.spin_joy_r.setValue(self.profile.joystick.radius)
            self.spin_joy_dz.setValue(self.profile.joystick.deadzone)
            self.chk_joy_center.setChecked(self.profile.joystick.initial_touch_center)
            self.chk_cam_pan.setChecked(self.profile.camera_pan.enabled)
            self.spin_cancel_ms.setValue(self.profile.cancel_zone.slide_duration_ms)
            self.spin_trig_press.setValue(self.profile.gamepad.trigger_press_threshold)
            self.chk_dinput_rs.setChecked(self.profile.gamepad.swap_dinput_right_stick)
            self.spin_dw.setValue(self.profile.viewport.desktop_width)
            self.spin_dh.setValue(self.profile.viewport.desktop_height)
            self.chk_show_hud.setChecked(self.profile.gamepad.show_hud_on_start)
            self.spin_overlay_alpha.setValue(self.profile.gamepad.overlay_opacity)
        finally:
            self._updating_ui = False

    def _apply_button_inspector(self) -> None:
        if self._updating_ui:
            return
        kind = self.canvas.selected_kind
        node_id = self.canvas.selected_id
        if kind == "button":
            m = self.profile.get_mapping(node_id)
            if m is None:
                return
            m.label = self.edit_label.text()
            m.action = self.combo_action.currentData()
            m.x = round(self.spin_x.value(), 4)
            m.y = round(self.spin_y.value(), 4)
            m.aim_radius = round(self.spin_aim_radius.value(), 3)
            m.aim_deadzone = round(self.spin_aim_dz.value(), 2)
            m.aim_start_delay_ms = self.spin_aim_delay.value()
            m.turbo_hz = round(self.spin_turbo_hz.value(), 1)
            m.invert_aim_y = self.chk_invert_y.isChecked()
            m.keep_last_aim = self.chk_keep_aim.isChecked()
            if m.action == "cancel":
                self.profile.cancel_zone.x = m.x
                self.profile.cancel_zone.y = m.y
            self.spin_aim_radius.setEnabled(m.action == "skill_aim")
            self.spin_aim_dz.setEnabled(m.action == "skill_aim")
            self.spin_aim_delay.setEnabled(m.action == "skill_aim")
            self.chk_invert_y.setEnabled(m.action == "skill_aim")
            self.chk_keep_aim.setEnabled(m.action == "skill_aim")
            self.spin_turbo_hz.setEnabled(m.action == "turbo_tap")
        elif kind == "joystick":
            self.profile.joystick.x = round(self.spin_x.value(), 4)
            self.profile.joystick.y = round(self.spin_y.value(), 4)
            self.profile.joystick.radius = round(self.spin_aim_radius.value(), 3)
        elif kind == "cancel_zone":
            self.profile.cancel_zone.x = round(self.spin_x.value(), 4)
            self.profile.cancel_zone.y = round(self.spin_y.value(), 4)
        elif kind == "camera_pan":
            self.profile.camera_pan.x = round(self.spin_x.value(), 4)
            self.profile.camera_pan.y = round(self.spin_y.value(), 4)
            self.profile.camera_pan.radius = round(self.spin_aim_radius.value(), 3)

        self.canvas.update()
        if self._overlay:
            self._overlay.canvas.update()
        if self._wayland_hud and not self._wayland_hud.closed:
            self._wayland_hud.mark_dirty()

    def _apply_global_settings(self) -> None:
        if self._updating_ui:
            return
        self.profile.gamepad.touch_backend = self.combo_backend.currentData() or "waydroid"
        self.profile.gamepad.grab_gamepad = self.chk_grab.isChecked()
        self.profile.joystick.enabled = self.chk_joy_enabled.isChecked()
        self.profile.joystick.radius = round(self.spin_joy_r.value(), 3)
        self.profile.joystick.deadzone = round(self.spin_joy_dz.value(), 2)
        self.profile.joystick.initial_touch_center = self.chk_joy_center.isChecked()
        self.profile.camera_pan.enabled = self.chk_cam_pan.isChecked()
        self.profile.cancel_zone.slide_duration_ms = self.spin_cancel_ms.value()
        self.profile.gamepad.trigger_press_threshold = round(self.spin_trig_press.value(), 2)
        self.profile.gamepad.trigger_release_threshold = max(
            0.05, round(self.profile.gamepad.trigger_press_threshold * 0.45, 2)
        )
        self.profile.gamepad.swap_dinput_right_stick = self.chk_dinput_rs.isChecked()

        dw = self.spin_dw.value()
        dh = self.spin_dh.value()
        self.profile.viewport.desktop_width = dw
        self.profile.viewport.desktop_height = dh
        self.profile.viewport.width = dw
        self.profile.viewport.height = dh
        self.profile.gamepad.show_hud_on_start = self.chk_show_hud.isChecked()
        self.profile.gamepad.overlay_opacity = round(self.spin_overlay_alpha.value(), 2)

        if self._touch_backend:
            self._touch_backend.set_viewport(self.profile.viewport)
        self.canvas.update()
        if self._overlay:
            if not self._overlay.canvas.edit_mode:
                self._overlay.canvas.hud_opacity = self.profile.gamepad.overlay_opacity
            self._overlay.canvas.update()
        if self._wayland_hud and not self._wayland_hud.closed:
            self._wayland_hud.mark_dirty()

    def _add_new_button(self) -> None:
        used = {m.button for m in self.profile.mappings}
        available = [b for b in LOGICAL_BUTTONS if b not in used]
        if not available:
            QMessageBox.information(self, "Đã đủ nút", "Tất cả nút tay cầm đã được gán trong profile này.")
            return
        btn, ok = QInputDialog.getItem(
            self, "Thêm nút mới", "Chọn nút tay cầm muốn thêm:", available, 0, False
        )
        if not ok or not btn:
            return
        action = "skill_aim" if btn in ("L1", "L2", "R1", "R2") else "tap"
        mapping = ButtonMapping(button=btn, label=f"Nút {btn}", action=action, x=0.5, y=0.5)
        self.profile.set_mapping(mapping)
        self.canvas.select_node("button", btn)
        self._sync_inspector_from_profile()

    def _delete_selected_button(self) -> None:
        if self.canvas.selected_kind != "button":
            return
        btn = self.canvas.selected_id
        if self.profile.remove_mapping(btn):
            self._select_default_node()
            self._sync_inspector_from_profile()
            self.canvas.update()

    # ------------------------------------------------------------------
    # Persistent Inline Alert Banner & 1-Click GitHub Updater
    # ------------------------------------------------------------------
    def _show_alert(
        self,
        message: str,
        level: str = "error",
        action_text: str = "",
        action_cb=None,
    ) -> None:
        palettes = {
            "error": ("#450a0a", "#ef4444", "#fecaca"),
            "warn": ("#451a03", "#f59e0b", "#fde68a"),
            "success": ("#052e16", "#22c55e", "#bbf7d0"),
        }
        bg, border, fg = palettes.get(level, palettes["error"])
        self.alert_bar.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border-bottom: 1px solid {border}; }}"
            f"QLabel {{ color: {fg}; background: transparent; border: none; }}"
        )
        self.alert_label.setText(message)
        self._alert_callback = action_cb
        if action_text and action_cb is not None:
            self.alert_action_btn.setText(action_text)
            self.alert_action_btn.setVisible(True)
        else:
            self.alert_action_btn.setVisible(False)
        self.alert_bar.setVisible(True)

    def _hide_alert(self) -> None:
        self.alert_bar.setVisible(False)
        self._alert_callback = None

    def _on_alert_action(self) -> None:
        cb = self._alert_callback
        self._hide_alert()
        if cb is not None:
            cb()

    def _run_github_update(self) -> None:
        if self._updating_repo:
            return
        self._updating_repo = True
        self.btn_update.setEnabled(False)
        self.btn_update.setText("⏳ Đang tải...")
        self.status.showMessage("Đang kiểm tra và tải bản cập nhật mới nhất từ GitHub...")

        def _worker() -> None:
            ok, msg = update_from_github()
            self._update_done_signal.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True, name="WayPad-GitUpdate").start()

    def _on_update_done(self, ok: bool, message: str) -> None:
        self._updating_repo = False
        self.btn_update.setEnabled(True)
        self.btn_update.setText("⬇ Cập nhật")
        if ok:
            needs_restart = "khởi động lại" in message.lower()
            self._show_alert(
                f"✅ {message}",
                level="success",
                action_text="↻ Khởi động lại" if needs_restart else "",
                action_cb=self._restart_app if needs_restart else None,
            )
            self.status.showMessage(message)
        else:
            self._show_alert(f"⚠ {message}", level="error")
            self.status.showMessage("Cập nhật từ GitHub thất bại.")

    def _restart_app(self) -> None:
        self._stop_mapper()
        if self._overlay:
            self._overlay.close()
        os.execv(sys.executable, [sys.executable, "-m", "waypad"])

    # ------------------------------------------------------------------
    # Start / Stop Real Mapper (Async — NEVER blocks Qt UI thread!)
    # ------------------------------------------------------------------
    def _set_start_button_state(self, state: str) -> None:
        if state == "connecting":
            self.btn_start.setEnabled(False)
            self.btn_start.setText("⏳ Đang kết nối...")
            self.btn_start.setObjectName("accentBtn")
        elif state == "running":
            self.btn_start.setEnabled(True)
            self.btn_start.setText("⏹ DỪNG MAP")
            self.btn_start.setObjectName("primaryStop")
        else:
            self.btn_start.setEnabled(True)
            self.btn_start.setText("▶ BẮT ĐẦU MAP")
            self.btn_start.setObjectName("primaryStart")
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)

    def _toggle_mapper(self) -> None:
        if self._connecting:
            return
        if self._running:
            self._stop_mapper()
        else:
            self._start_mapper()

    def _start_mapper(self, force_backend: str | None = None) -> None:
        if self._connecting or self._running:
            return
        if self._demo_active:
            self._toggle_demo()

        device_path = self.device_combo.currentData()
        if not device_path:
            self._show_alert(
                "Chưa thấy tay cầm trong /dev/input/event*. Kết nối tay cầm (USB/Bluetooth) rồi bấm ↻ để quét lại.",
                level="warn",
            )
            return

        self._hide_alert()
        backend_mode = force_backend or self.profile.gamepad.touch_backend
        viewport_copy = self.profile.viewport

        self._connecting = True
        self._set_start_button_state("connecting")
        self.status.showMessage(
            "Đang mở kết nối Waydroid Direct (nhập mật khẩu pkexec/sudo nếu được hỏi)..."
            if backend_mode == "waydroid"
            else "Đang khởi tạo màn hình cảm ứng ảo Linux uinput..."
        )

        def _connect_worker() -> None:
            try:
                if backend_mode == "waydroid":
                    backend: BaseTouchBackend = WaydroidDirectTouchDevice(
                        viewport_copy,
                        on_disconnect=self._backend_disconnect_signal.emit,
                    )
                    label = f"Waydroid Direct ({backend.display_width}x{backend.display_height})"
                else:
                    backend = UInputTouchDevice(viewport_copy)
                    label = "Linux uinput MT-B"
                self._connect_ok_signal.emit(backend, label, device_path)
            except Exception as exc:
                self._connect_err_signal.emit(backend_mode, device_path, str(exc))

        threading.Thread(target=_connect_worker, daemon=True, name="WayPad-Connect").start()

    def _on_connect_ok(self, backend: BaseTouchBackend, backend_label: str, device_path: str) -> None:
        self._connecting = False
        if self._closing:
            backend.close()
            return

        self._touch_backend = backend
        self._engine = MobaMapperEngine(self.profile, self._touch_backend)
        self._engine.add_log(f"Kết nối thành công: {backend_label}")
        self._engine.start_ticker()
        self._reader = GamepadReaderThread(
            device_path=device_path,
            settings=self.profile.gamepad,
            on_event=self._engine.handle_event,
            on_error=self._gamepad_error_signal.emit,
            grab=self.profile.gamepad.grab_gamepad,
            on_log=self._engine.add_log,
        )
        self._reader.start()
        self._running = True
        self._set_start_button_state("running")

        hud_tag = ""
        if self.profile.gamepad.show_hud_on_start and not self._is_play_hud_active():
            hud_mode = self._open_play_hud()
            if hud_mode:
                hud_tag = f" • HUD={hud_mode}"

        grab_tag = "Grab=BẬT" if self.profile.gamepad.grab_gamepad else "Grab=TẮT"
        self.status.showMessage(f"ĐANG CHẠY • {backend_label} • {grab_tag}{hud_tag} • Tay cầm: {device_path}")

    def _on_connect_err(self, backend_mode: str, device_path: str, error_msg: str) -> None:
        self._connecting = False
        self._set_start_button_state("idle")
        first_line = error_msg.replace("\n", " • ")
        if backend_mode == "waydroid":
            self._show_alert(
                f"Không kết nối được Waydroid Direct: {first_line}",
                level="error",
                action_text="Dùng uinput dự phòng",
                action_cb=lambda: self._start_mapper(force_backend="uinput"),
            )
            self.status.showMessage("Kết nối Waydroid Direct thất bại — hãy mở cửa sổ Waydroid hoặc dùng uinput dự phòng.")
        else:
            self._show_alert(
                f"Lỗi tạo màn hình cảm ứng ảo (/dev/uinput): {first_line} • Chạy './install.sh' để cấp quyền.",
                level="error",
            )
            self.status.showMessage("Không thể khởi tạo /dev/uinput.")

    def _on_backend_disconnect(self, message: str) -> None:
        if not self._running:
            return
        self._stop_mapper()
        self._show_alert(
            f"⚠ {message}",
            level="warn",
            action_text="Kết nối lại",
            action_cb=self._start_mapper,
        )

    def _stop_mapper(self) -> None:
        self._running = False
        self._connecting = False
        if self._reader is not None:
            self._reader.stop()
            self._reader.join(timeout=1.0)
            self._reader = None
        if self._engine is not None:
            self._engine.stop_ticker()
            self._engine.release_all()
            self._engine = None
        if self._touch_backend is not None:
            self._touch_backend.close()
            self._touch_backend = None

        self._close_play_hud()
        self._set_start_button_state("idle")
        self.canvas.set_snapshot(EngineSnapshot())
        if self._overlay:
            self._overlay.set_snapshot(EngineSnapshot())
        self.status.showMessage("Đã dừng mapper.")

    def _on_gamepad_error(self, message: str) -> None:
        self._stop_mapper()
        self._show_alert(f"Lỗi tay cầm: {message}", level="error")

    # ------------------------------------------------------------------
    # On-Screen Button HUD (Wayland Layer-Shell + Qt Fallback) & Edit Overlay
    # ------------------------------------------------------------------
    def _is_play_hud_active(self) -> bool:
        if self._wayland_hud is not None and not self._wayland_hud.closed:
            return True
        if self._overlay is not None and self._overlay.isVisible() and not self._overlay.canvas.edit_mode:
            return True
        return False

    def _open_play_hud(self) -> str:
        """Show click-through always-on-top ShootingPlus button HUD over Waydroid."""
        self._close_play_hud()
        if self._overlay is not None and self._overlay.isVisible():
            self._overlay.close()
            self._overlay = None

        # 1. Native Wayland Layer-Shell OVERLAY (works above fullscreen Waydroid on KDE 6, Hyprland, Sway)
        try:
            self._wayland_hud = WaylandLayerHud(self.profile)
            self.btn_overlay.setText("👁 Ẩn nút")
            if self._engine:
                self._engine.add_log(
                    f"Đã bật HUD nút trên màn hình (Wayland Layer-Shell {self._wayland_hud.width}x{self._wayland_hud.height})"
                )
            return "Wayland Layer"
        except WaylandLayerShellUnsupported:
            self._wayland_hud = None
        except Exception:
            self._wayland_hud = None

        # 2. Fallback: Qt click-through overlay (works on X11 / GNOME)
        self._overlay = WaydroidOverlayWindow(self.profile)
        self._overlay.save_requested.connect(self._save_profile)
        self._overlay.canvas.profile_modified.connect(self._sync_inspector_from_profile)
        self._overlay.canvas.profile_modified.connect(self.canvas.update)
        self._overlay.closed.connect(self._on_overlay_closed)
        self._overlay.set_click_through(True)
        self.btn_overlay.setText("👁 Ẩn nút")
        if self._engine:
            self._engine.add_log("Đã bật HUD nút trên màn hình (Qt Overlay xuyên chuột)")
        return "Qt Overlay"

    def _close_play_hud(self) -> None:
        if self._wayland_hud is not None:
            self._wayland_hud.close()
            self._wayland_hud = None
        if self._overlay is not None and not self._overlay.canvas.edit_mode:
            self._overlay.close()
            self._overlay = None
        self.btn_overlay.setText("👁 Hiện nút")

    def _toggle_play_hud(self) -> None:
        if self._is_play_hud_active():
            self._close_play_hud()
            self.status.showMessage("Đã ẩn nút HUD trên màn hình.")
        else:
            mode = self._open_play_hud()
            self.status.showMessage(f"Đang hiện nút HUD xuyên chuột trên màn hình ({mode}).")

    def _toggle_edit_overlay(self) -> None:
        self._close_play_hud()
        if self._overlay is not None and self._overlay.isVisible():
            self._overlay.close()
            self._overlay = None
            return
        self._overlay = WaydroidOverlayWindow(self.profile)
        self._overlay.save_requested.connect(self._save_profile)
        self._overlay.canvas.profile_modified.connect(self._sync_inspector_from_profile)
        self._overlay.canvas.profile_modified.connect(self.canvas.update)
        self._overlay.closed.connect(self._on_overlay_closed)
        self._overlay.show()
        self.status.showMessage("Đã mở Overlay kéo chỉnh nút trên Waydroid.")

    def _on_overlay_closed(self) -> None:
        self._overlay = None
        if self._wayland_hud is None or self._wayland_hud.closed:
            self.btn_overlay.setText("👁 Hiện nút")

    def _toggle_demo(self) -> None:
        if self._demo_active:
            self._demo_active = False
            if self._demo_engine:
                self._demo_engine.release_all()
            self._demo_engine = None
            self._demo_touch = None
            self.btn_demo.setText("▶ Demo")
            self.canvas.set_snapshot(EngineSnapshot())
            self.status.showMessage("Đã tắt chế độ Demo.")
            return

        if self._running:
            self._stop_mapper()

        self._demo_phase = 0.0
        self._demo_touch = MockTouchDevice(self.profile.viewport, record=False)
        self._demo_engine = MobaMapperEngine(self.profile, self._demo_touch)
        self._demo_active = True
        self.btn_demo.setText("⏹ Dừng Demo")
        self.status.showMessage("Đang chạy Demo: Analog Trái di chuyển + Giữ L1/R1/R2 xoay Analog Phải ngắm chiêu!")

    def _step_demo(self) -> None:
        if not self._demo_engine:
            return
        self._demo_phase += 0.016
        t = self._demo_phase
        eng = self._demo_engine

        # Continuous circular movement on Left Stick
        lx = math.cos(t * 1.4) * 0.85
        ly = math.sin(t * 1.4) * 0.85
        eng.handle_event(GamepadEvent(kind="left_stick", x=lx, y=ly))

        # Cycle through L1 -> R1 -> R2 -> L2 every 2.4 seconds
        cycle = t % 9.6
        skills = ["L1", "R1", "R2", "L2"]
        idx = int(cycle // 2.4)
        local_t = cycle % 2.4
        active_btn = skills[idx]

        for b in skills:
            should_hold = (b == active_btn) and (0.25 <= local_t <= 2.0)
            is_held = b in eng.get_snapshot().pressed_buttons
            if should_hold != is_held:
                eng.handle_event(GamepadEvent(kind="button", button=b, pressed=should_hold))

        # Rotate Right Stick smoothly while holding the skill
        rx = math.cos(t * 3.0) * 0.92
        ry = math.sin(t * 3.0) * 0.92
        eng.handle_event(GamepadEvent(kind="right_stick", x=rx, y=ry))
        eng.tick()

    def _on_ui_tick(self) -> None:
        snap: EngineSnapshot | None = None
        if self._demo_active:
            self._step_demo()
            if self._demo_engine:
                snap = self._demo_engine.get_snapshot()
        elif self._running and self._engine:
            snap = self._engine.get_snapshot()

        if self._wayland_hud is not None:
            if self._wayland_hud.closed:
                self._wayland_hud = None
                self.btn_overlay.setText("👁 Hiện nút")
            else:
                self._wayland_hud.update_snapshot(snap if snap is not None else EngineSnapshot())

        if snap is None:
            return

        self.canvas.set_snapshot(snap)
        if self._overlay and self._overlay.isVisible():
            self._overlay.set_snapshot(snap)

        # Update Telemetry tab widgets
        self.ls_radar.set_xy(snap.lx, snap.ly)
        self.rs_radar.set_xy(snap.rx, snap.ry)
        self.bar_l2.setValue(int(round(snap.l2 * 100)))
        self.bar_r2.setValue(int(round(snap.r2 * 100)))
        self.lbl_pressed.setText(", ".join(sorted(snap.pressed_buttons)) or "Không có")
        self.lbl_active_skill.setText(snap.active_skill_button or "Không có")
        if snap.touches:
            desc = " | ".join(
                f"Slot {pt.slot} ({pt.tag or '?'}: {pt.nx:.2f},{pt.ny:.2f})" for pt in snap.touches
            )
            self.lbl_touches.setText(desc)
        else:
            self.lbl_touches.setText("0 ngón")

        if snap.recent_logs:
            log_text = "\n".join(snap.recent_logs[-20:])
            if self.log_view.toPlainText() != log_text:
                self.log_view.setPlainText(log_text)
                sb = self.log_view.verticalScrollBar()
                if sb is not None:
                    sb.setValue(sb.maximum())

    def closeEvent(self, event) -> None:
        self._closing = True
        self._stop_mapper()
        self._close_play_hud()
        if self._overlay:
            self._overlay.close()
        super().closeEvent(event)
