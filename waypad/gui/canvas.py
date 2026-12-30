"""Interactive MOBA HUD mapping canvas with drag-and-drop buttons, aim rings, and live telemetry."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from waypad.config import ButtonMapping, Profile
from waypad.engine import EngineSnapshot

NodeKind = Literal["button", "joystick", "cancel_zone", "camera_pan"]


class MappingCanvas(QWidget):
    """ShootingPlus V3-style visual editor canvas.

    Supports:
    - Dragging Joystick (LS), Cancel Zone, Camera Pan, and all mapped buttons (L1/L2/R1/R2/A/B/X/Y...)
    - Mouse-wheel resizing of aim_radius (on skill_aim buttons) or joystick radius
    - Optional game screenshot background OR clean esports MOBA HUD grid
    - Transparent overlay mode (no opaque background, click-through safe)
    - Live rendering of virtual touch fingers, pressed highlights, and RS aim direction vector
    """

    selection_changed = pyqtSignal(str, str)  # (node_kind, node_id)
    profile_modified = pyqtSignal()

    def __init__(
        self,
        profile: Profile,
        transparent_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.profile = profile
        self.transparent_mode = transparent_mode
        self.edit_mode = True
        self.hud_opacity = 1.0

        self.selected_kind: NodeKind = "button"
        self.selected_id: str = "L1"
        self.snapshot = EngineSnapshot()

        self._bg_pixmap: QPixmap | None = None
        self._dragging: tuple[NodeKind, str] | None = None
        self._drag_offset = QPointF(0.0, 0.0)
        self._hover: tuple[NodeKind, str] | None = None

        self.setMouseTracking(True)
        self.setMinimumSize(640, 360)
        if profile.background_image:
            self.load_background(profile.background_image)

    def set_profile(self, profile: Profile) -> None:
        self.profile = profile
        if profile.background_image and Path(profile.background_image).is_file():
            self.load_background(profile.background_image)
        else:
            self._bg_pixmap = None
        if self.selected_kind == "button" and not profile.get_mapping(self.selected_id):
            if profile.mappings:
                self.selected_id = profile.mappings[0].button
            else:
                self.selected_kind = "joystick"
                self.selected_id = "LS"
        self.update()

    def load_background(self, image_path: str) -> bool:
        pix = QPixmap(image_path)
        if pix.isNull():
            self._bg_pixmap = None
            return False
        self._bg_pixmap = pix
        self.profile.background_image = image_path
        self.update()
        return True

    def clear_background(self) -> None:
        self._bg_pixmap = None
        self.profile.background_image = ""
        self.update()

    def set_snapshot(self, snapshot: EngineSnapshot) -> None:
        self.snapshot = snapshot
        self.update()

    def select_node(self, kind: NodeKind, node_id: str) -> None:
        self.selected_kind = kind
        self.selected_id = node_id
        self.selection_changed.emit(kind, node_id)
        self.update()

    # ------------------------------------------------------------------
    # Viewport geometry inside widget (maintains profile aspect ratio)
    # ------------------------------------------------------------------
    def canvas_rect(self) -> QRectF:
        if self.transparent_mode:
            return QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        margin = 16.0
        avail_w = max(100.0, self.width() - margin * 2)
        avail_h = max(100.0, self.height() - margin * 2)
        ar = self.profile.viewport.aspect_ratio
        if avail_w / avail_h > ar:
            h = avail_h
            w = h * ar
        else:
            w = avail_w
            h = w / ar
        x = (self.width() - w) / 2.0
        y = (self.height() - h) / 2.0
        return QRectF(x, y, w, h)

    def _norm_to_widget(self, nx: float, ny: float, rect: QRectF) -> QPointF:
        return QPointF(rect.left() + nx * rect.width(), rect.top() + ny * rect.height())

    def _widget_to_norm(self, pt: QPointF, rect: QRectF) -> tuple[float, float]:
        nx = (pt.x() - rect.left()) / max(1.0, rect.width())
        ny = (pt.y() - rect.top()) / max(1.0, rect.height())
        return max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny))

    def _hit_test(self, pos: QPointF) -> tuple[NodeKind, str] | None:
        rect = self.canvas_rect()
        # Check mapped buttons in reverse order (topmost drawn first)
        for m in reversed(self.profile.mappings):
            center = self._norm_to_widget(m.x, m.y, rect)
            r = 28.0 if m.action == "skill_aim" else 23.0
            if math.hypot(pos.x() - center.x(), pos.y() - center.y()) <= r:
                return ("button", m.button)

        # Cancel zone
        cz = self.profile.cancel_zone
        c_pt = self._norm_to_widget(cz.x, cz.y, rect)
        if math.hypot(pos.x() - c_pt.x(), pos.y() - c_pt.y()) <= 26.0:
            return ("cancel_zone", "CANCEL")

        # Joystick
        if self.profile.joystick.enabled:
            j_pt = self._norm_to_widget(self.profile.joystick.x, self.profile.joystick.y, rect)
            if math.hypot(pos.x() - j_pt.x(), pos.y() - j_pt.y()) <= 34.0:
                return ("joystick", "LS")

        # Camera pan
        if self.profile.camera_pan.enabled:
            cam_pt = self._norm_to_widget(self.profile.camera_pan.x, self.profile.camera_pan.y, rect)
            if math.hypot(pos.x() - cam_pt.x(), pos.y() - cam_pt.y()) <= 26.0:
                return ("camera_pan", "CAM")

        return None

    # ------------------------------------------------------------------
    # Mouse interaction (Drag & Wheel resize)
    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if not self.edit_mode or event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        hit = self._hit_test(pos)
        if hit is None:
            return
        kind, node_id = hit
        self.selected_kind = kind
        self.selected_id = node_id
        self._dragging = hit

        rect = self.canvas_rect()
        nx, ny = self._get_node_pos(kind, node_id)
        center = self._norm_to_widget(nx, ny, rect)
        self._drag_offset = center - pos
        self.selection_changed.emit(kind, node_id)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self.edit_mode:
            return
        pos = event.position()
        if self._dragging is not None:
            kind, node_id = self._dragging
            rect = self.canvas_rect()
            nx, ny = self._widget_to_norm(pos + self._drag_offset, rect)
            self._set_node_pos(kind, node_id, nx, ny)
            self.profile_modified.emit()
            self.update()
        else:
            hit = self._hit_test(pos)
            if hit != self._hover:
                self._hover = hit
                self.setCursor(
                    Qt.CursorShape.OpenHandCursor if hit is not None else Qt.CursorShape.ArrowCursor
                )
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging is not None:
            self._dragging = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.edit_mode:
            return
        delta = 0.01 if event.angleDelta().y() > 0 else -0.01
        if self.selected_kind == "button":
            m = self.profile.get_mapping(self.selected_id)
            if m and m.action == "skill_aim":
                m.aim_radius = max(0.05, min(0.45, round(m.aim_radius + delta, 3)))
                self.profile_modified.emit()
                self.update()
        elif self.selected_kind == "joystick":
            j = self.profile.joystick
            j.radius = max(0.05, min(0.35, round(j.radius + delta, 3)))
            self.profile_modified.emit()
            self.update()
        elif self.selected_kind == "camera_pan":
            cam = self.profile.camera_pan
            cam.radius = max(0.05, min(0.40, round(cam.radius + delta, 3)))
            self.profile_modified.emit()
            self.update()

    def _get_node_pos(self, kind: NodeKind, node_id: str) -> tuple[float, float]:
        if kind == "joystick":
            return self.profile.joystick.x, self.profile.joystick.y
        if kind == "cancel_zone":
            return self.profile.cancel_zone.x, self.profile.cancel_zone.y
        if kind == "camera_pan":
            return self.profile.camera_pan.x, self.profile.camera_pan.y
        m = self.profile.get_mapping(node_id)
        return (m.x, m.y) if m else (0.5, 0.5)

    def _set_node_pos(self, kind: NodeKind, node_id: str, nx: float, ny: float) -> None:
        nx, ny = round(nx, 4), round(ny, 4)
        if kind == "joystick":
            self.profile.joystick.x = nx
            self.profile.joystick.y = ny
        elif kind == "cancel_zone":
            self.profile.cancel_zone.x = nx
            self.profile.cancel_zone.y = ny
        elif kind == "camera_pan":
            self.profile.camera_pan.x = nx
            self.profile.camera_pan.y = ny
        else:
            m = self.profile.get_mapping(node_id)
            if m:
                m.x = nx
                m.y = ny
                # Keep cancel button synced with cancel zone if it's the cancel action
                if m.action == "cancel":
                    self.profile.cancel_zone.x = nx
                    self.profile.cancel_zone.y = ny

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = self.canvas_rect()

        if not self.transparent_mode:
            self._paint_studio_backdrop(p, rect)
        elif self.edit_mode:
            p.fillRect(self.rect(), QColor(10, 14, 24, 90))
        else:
            paint_play_hud(p, rect, self.profile, self.snapshot, opacity=self.hud_opacity)
            p.end()
            return

        p.setOpacity(self.hud_opacity)

        # 1. Draw Joystick (Left Stick)
        if self.profile.joystick.enabled:
            self._paint_joystick(p, rect)

        # 2. Draw Camera Pan anchor (if enabled)
        if self.profile.camera_pan.enabled:
            self._paint_camera_pan(p, rect)

        # 3. Draw Cancel Zone
        self._paint_cancel_zone(p, rect)

        # 4. Draw skill aim rings (under badges)
        for m in self.profile.mappings:
            if m.action == "skill_aim":
                self._paint_aim_ring(p, rect, m)

        # 5. Draw live aiming vector line
        if self.snapshot.aim_origin and self.snapshot.aim_target:
            o_pt = self._norm_to_widget(*self.snapshot.aim_origin, rect)
            t_pt = self._norm_to_widget(*self.snapshot.aim_target, rect)
            aim_pen = QPen(QColor("#fbbf24"), 3.0)
            aim_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(aim_pen)
            p.drawLine(o_pt, t_pt)
            p.setBrush(QBrush(QColor("#fbbf24")))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(t_pt, 7.0, 7.0)

        # 6. Draw all button badges
        for m in self.profile.mappings:
            self._paint_button_badge(p, rect, m)

        # 7. Draw active virtual multi-touch fingers
        for pt in self.snapshot.touches:
            wpt = self._norm_to_widget(pt.nx, pt.ny, rect)
            glow = QRadialGradient(wpt, 22.0)
            glow.setColorAt(0.0, QColor(56, 189, 248, 220))
            glow.setColorAt(0.6, QColor(56, 189, 248, 90))
            glow.setColorAt(1.0, QColor(56, 189, 248, 0))
            p.setBrush(QBrush(glow))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(wpt, 22.0, 22.0)

            p.setBrush(QBrush(QColor("#e0f2fe")))
            p.setPen(QPen(QColor("#0284c7"), 2.0))
            p.drawEllipse(wpt, 8.0, 8.0)

            p.setPen(QColor("#0f172a"))
            p.setFont(QFont("Sans Serif", 7, QFont.Weight.Bold))
            p.drawText(
                QRectF(wpt.x() - 10, wpt.y() - 8, 20, 16),
                Qt.AlignmentFlag.AlignCenter,
                str(pt.slot),
            )

        p.end()

    def _paint_studio_backdrop(self, p: QPainter, rect: QRectF) -> None:
        # Outer dark canvas frame
        p.fillRect(self.rect(), QColor("#090d16"))

        # Clip rounded 16:9 viewport
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12.0, 12.0)
        p.save()
        p.setClipPath(clip)

        if self._bg_pixmap is not None:
            scaled = self._bg_pixmap.scaled(
                int(rect.width()),
                int(rect.height()),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(rect.toRect(), scaled)
            # Subtle dark scrim so badges always pop
            p.fillRect(rect, QColor(8, 12, 22, 65))
        else:
            # Stylized MOBA arena grid backdrop
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, QColor("#0f172a"))
            grad.setColorAt(0.5, QColor("#111c33"))
            grad.setColorAt(1.0, QColor("#0b1324"))
            p.fillRect(rect, grad)

            # Subtle tactical grid
            p.setPen(QPen(QColor(148, 163, 184, 24), 1.0))
            step_x = rect.width() / 16.0
            step_y = rect.height() / 9.0
            for i in range(1, 16):
                x = rect.left() + i * step_x
                p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            for j in range(1, 9):
                y = rect.top() + j * step_y
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

            # Mini-map silhouette in top-left for visual MOBA orientation
            mm_size = rect.height() * 0.24
            mm_rect = QRectF(rect.left() + 14, rect.top() + 14, mm_size, mm_size)
            p.setPen(QPen(QColor(56, 189, 248, 70), 1.5))
            p.setBrush(QBrush(QColor(15, 23, 42, 130)))
            p.drawRoundedRect(mm_rect, 8.0, 8.0)
            p.setPen(QColor(148, 163, 184, 110))
            p.setFont(QFont("Sans Serif", 8, QFont.Weight.DemiBold))
            p.drawText(mm_rect, Qt.AlignmentFlag.AlignCenter, "MINIMAP\n(16:9 Waydroid)")

            # Watermark instructions in center
            p.setPen(QColor(148, 163, 184, 70))
            p.setFont(QFont("Sans Serif", 11, QFont.Weight.Medium))
            p.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter,
                f"{self.profile.name}\nKéo thả các nút vào đúng vị trí HUD game (hoặc nạp ảnh chụp màn hình game)",
            )

        p.restore()

        # Viewport border
        p.setPen(QPen(QColor("#1e293b"), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 12.0, 12.0)

    def _paint_joystick(self, p: QPainter, rect: QRectF) -> None:
        j = self.profile.joystick
        center = self._norm_to_widget(j.x, j.y, rect)
        r_px = j.radius * rect.height()
        selected = self.selected_kind == "joystick"

        # Outer movement circle
        ring_color = QColor("#38bdf8") if selected else QColor(56, 189, 248, 150)
        p.setBrush(QBrush(QColor(56, 189, 248, 30 if selected else 18)))
        pen = QPen(ring_color, 2.5 if selected else 1.8, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawEllipse(center, r_px, r_px)

        # Inner stick knob (shifted by live LS if active)
        knob_x = center.x() + self.snapshot.lx * r_px * 0.75
        knob_y = center.y() + self.snapshot.ly * r_px * 0.75
        knob = QPointF(knob_x, knob_y)
        p.setBrush(QBrush(QColor(14, 165, 233, 200)))
        p.setPen(QPen(QColor("#e0f2fe"), 2.0))
        p.drawEllipse(knob, 24.0, 24.0)

        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Sans Serif", 10, QFont.Weight.Bold))
        p.drawText(
            QRectF(knob.x() - 24, knob.y() - 12, 48, 24),
            Qt.AlignmentFlag.AlignCenter,
            "LS",
        )

        # Subtitle
        p.setPen(QColor("#bae6fd"))
        p.setFont(QFont("Sans Serif", 8))
        p.drawText(
            QRectF(center.x() - 85, center.y() + r_px + 4, 170, 18),
            Qt.AlignmentFlag.AlignCenter,
            "Di chuyển (Analog Trái)",
        )

    def _paint_camera_pan(self, p: QPainter, rect: QRectF) -> None:
        cam = self.profile.camera_pan
        center = self._norm_to_widget(cam.x, cam.y, rect)
        r_px = cam.radius * rect.height()
        selected = self.selected_kind == "camera_pan"

        p.setBrush(QBrush(QColor(20, 184, 166, 22)))
        p.setPen(QPen(QColor("#2dd4bf"), 2.0 if selected else 1.4, Qt.PenStyle.DotLine))
        p.drawEllipse(center, r_px, r_px)

        p.setBrush(QBrush(QColor(13, 148, 136, 200)))
        p.setPen(QPen(QColor("#ccfbf1"), 1.8))
        p.drawEllipse(center, 20.0, 20.0)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Sans Serif", 8, QFont.Weight.Bold))
        p.drawText(QRectF(center.x() - 20, center.y() - 10, 40, 20), Qt.AlignmentFlag.AlignCenter, "CAM")

    def _paint_cancel_zone(self, p: QPainter, rect: QRectF) -> None:
        cz = self.profile.cancel_zone
        center = self._norm_to_widget(cz.x, cz.y, rect)
        selected = self.selected_kind == "cancel_zone"
        has_cancel_btn_here = any(
            m.action == "cancel" and math.hypot(m.x - cz.x, m.y - cz.y) < 0.03
            for m in self.profile.mappings
        )

        ring_r = 31.0 if has_cancel_btn_here else 26.0
        p.setBrush(QBrush(QColor(244, 63, 94, 42 if selected else 22)))
        p.setPen(QPen(QColor("#fb7185"), 2.4 if selected else 1.7, Qt.PenStyle.DashLine))
        p.drawEllipse(center, ring_r, ring_r)

        p.setPen(QColor("#fecdd3"))
        p.setFont(QFont("Sans Serif", 8, QFont.Weight.Bold))
        if has_cancel_btn_here:
            p.drawText(
                QRectF(center.x() - 48, center.y() - ring_r - 18, 96, 16),
                Qt.AlignmentFlag.AlignCenter,
                "✕ VÙNG HỦY",
            )
        else:
            p.drawText(
                QRectF(center.x() - 34, center.y() - 26, 68, 52),
                Qt.AlignmentFlag.AlignCenter,
                "✕ HỦY",
            )

    def _paint_aim_ring(self, p: QPainter, rect: QRectF, m: ButtonMapping) -> None:
        center = self._norm_to_widget(m.x, m.y, rect)
        r_px = m.aim_radius * rect.height()
        selected = self.selected_kind == "button" and self.selected_id == m.button
        is_aiming = self.snapshot.active_skill_button == m.button

        col = QColor(m.display_color)
        if is_aiming:
            fill = QColor(col.red(), col.green(), col.blue(), 46)
            stroke = QColor("#fbbf24")
            width = 2.6
        elif selected:
            fill = QColor(col.red(), col.green(), col.blue(), 34)
            stroke = col
            width = 2.2
        else:
            fill = QColor(col.red(), col.green(), col.blue(), 12)
            stroke = QColor(col.red(), col.green(), col.blue(), 95)
            width = 1.2

        p.setBrush(QBrush(fill))
        p.setPen(QPen(stroke, width, Qt.PenStyle.DashLine))
        p.drawEllipse(center, r_px, r_px)

    def _paint_button_badge(self, p: QPainter, rect: QRectF, m: ButtonMapping) -> None:
        center = self._norm_to_widget(m.x, m.y, rect)
        selected = self.selected_kind == "button" and self.selected_id == m.button
        pressed = m.button in self.snapshot.pressed_buttons
        is_skill = m.action == "skill_aim"
        radius = 25.0 if is_skill else 20.0

        base = QColor(m.display_color)
        if pressed:
            fill = base.lighter(135)
            border = QColor("#ffffff")
            border_w = 3.2
        elif selected:
            fill = QColor(base.red(), base.green(), base.blue(), 230)
            border = QColor("#f8fafc")
            border_w = 2.8
        else:
            fill = QColor(base.red(), base.green(), base.blue(), 190)
            border = QColor(248, 250, 252, 180)
            border_w = 1.6

        # Outer selection halo
        if selected or pressed:
            halo = QColor(base.red(), base.green(), base.blue(), 75)
            p.setBrush(QBrush(halo))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(center, radius + 7.0, radius + 7.0)

        p.setBrush(QBrush(fill))
        p.setPen(QPen(border, border_w))
        p.drawEllipse(center, radius, radius)

        # Button short name (e.g. L1, R2, A, D↑)
        short = (
            m.button.replace("DPAD_UP", "▲")
            .replace("DPAD_DOWN", "▼")
            .replace("DPAD_LEFT", "◀")
            .replace("DPAD_RIGHT", "▶")
            .replace("SELECT", "SEL")
            .replace("START", "STA")
        )
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Sans Serif", 9 if len(short) <= 3 else 8, QFont.Weight.Bold))
        p.drawText(
            QRectF(center.x() - radius, center.y() - 10, radius * 2, 20),
            Qt.AlignmentFlag.AlignCenter,
            short,
        )

        # Small RS badge indicator for skill_aim nodes
        if is_skill:
            tag_rect = QRectF(center.x() + 10, center.y() - radius - 4, 24, 14)
            p.setBrush(QBrush(QColor("#0f172a")))
            p.setPen(QPen(QColor("#fbbf24"), 1.2))
            p.drawRoundedRect(tag_rect, 4.0, 4.0)
            p.setPen(QColor("#fbbf24"))
            p.setFont(QFont("Sans Serif", 7, QFont.Weight.Bold))
            p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, "RS")

        # Label underneath
        if m.label:
            pill_w = max(62.0, min(96.0, len(m.label) * 7.0 + 14.0))
            lbl_rect = QRectF(center.x() - pill_w / 2.0, center.y() + radius + 3, pill_w, 16)
            p.setBrush(QBrush(QColor(15, 23, 42, 195)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(lbl_rect, 4.0, 4.0)
            p.setPen(QColor("#e2e8f0"))
            p.setFont(QFont("Sans Serif", 8))
            p.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, m.label)


def _short_button_name(button: str) -> str:
    return (
        button.replace("DPAD_UP", "▲")
        .replace("DPAD_DOWN", "▼")
        .replace("DPAD_LEFT", "◀")
        .replace("DPAD_RIGHT", "▶")
        .replace("SELECT", "SEL")
        .replace("START", "STA")
    )


def paint_play_hud(
    p: QPainter,
    rect: QRectF,
    profile: Profile,
    snapshot: EngineSnapshot,
    opacity: float = 0.78,
) -> None:
    """Render clean, high-contrast ShootingPlus V3 keycap overlays on top of a live MOBA match.

    Designed for instant peripheral readability without obstructing the arena:
    - Idle state shows compact dark-glass keycap badges (`L1`, `R1`, `R2`, `L2`, `A`, `B`, `X`, `Y`, `LS`).
    - Active skill press lights up its aim ring, golden RS direction vector, and bright white halo.
    """
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setOpacity(max(0.15, min(1.0, opacity)))

    def to_pt(nx: float, ny: float) -> QPointF:
        return QPointF(rect.left() + nx * rect.width(), rect.top() + ny * rect.height())

    # 1. Compact Left-Stick indicator (subtle ring when idle, glowing thumb dot when moving)
    if profile.joystick.enabled:
        j = profile.joystick
        jc = to_pt(j.x, j.y)
        r_px = j.radius * rect.height()
        moving = math.hypot(snapshot.lx, snapshot.ly) > j.deadzone
        p.setBrush(QBrush(QColor(15, 23, 42, 70 if moving else 45)))
        p.setPen(QPen(QColor(56, 189, 248, 220 if moving else 135), 2.2 if moving else 1.5))
        p.drawEllipse(jc, r_px * 0.78, r_px * 0.78)

        kx = jc.x() + snapshot.lx * r_px * 0.65
        ky = jc.y() + snapshot.ly * r_px * 0.65
        knob = QPointF(kx, ky)
        p.setBrush(QBrush(QColor(14, 165, 233, 230) if moving else QColor(15, 23, 42, 195)))
        p.setPen(QPen(QColor("#ffffff") if moving else QColor("#38bdf8"), 2.0))
        p.drawEllipse(knob, 16.0, 16.0)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Sans Serif", 8, QFont.Weight.Bold))
        p.drawText(QRectF(knob.x() - 16, knob.y() - 9, 32, 18), Qt.AlignmentFlag.AlignCenter, "LS")

    # 2. Active skill aim ring + golden aim ray (ONLY shown while holding a skill!)
    if snapshot.active_skill_button:
        active_map = profile.get_mapping(snapshot.active_skill_button)
        if active_map is not None and active_map.action == "skill_aim":
            ac = to_pt(active_map.x, active_map.y)
            ar_px = active_map.aim_radius * rect.height()
            p.setBrush(QBrush(QColor(251, 191, 36, 28)))
            p.setPen(QPen(QColor(251, 191, 36, 210), 2.2, Qt.PenStyle.DashLine))
            p.drawEllipse(ac, ar_px, ar_px)

    if snapshot.aim_origin and snapshot.aim_target:
        o_pt = to_pt(*snapshot.aim_origin)
        t_pt = to_pt(*snapshot.aim_target)
        aim_pen = QPen(QColor("#fbbf24"), 3.2)
        aim_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(aim_pen)
        p.drawLine(o_pt, t_pt)
        p.setBrush(QBrush(QColor("#fef08a")))
        p.setPen(QPen(QColor("#f59e0b"), 1.8))
        p.drawEllipse(t_pt, 7.0, 7.0)

    # 3. Crisp ShootingPlus-style keycap badges for every mapped button
    for m in profile.mappings:
        c = to_pt(m.x, m.y)
        pressed = m.button in snapshot.pressed_buttons
        is_skill = m.action == "skill_aim"
        base = QColor(m.display_color)
        rad = 18.0 if is_skill else 15.0

        # Dark drop shadow halo so white text stays legible over bright game skills
        p.setBrush(QBrush(QColor(0, 0, 0, 130)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(c, rad + 3.0, rad + 3.0)

        if pressed:
            p.setBrush(QBrush(base.lighter(125)))
            p.setPen(QPen(QColor("#ffffff"), 2.8))
        else:
            p.setBrush(QBrush(QColor(15, 23, 42, 215)))
            p.setPen(QPen(base, 2.3))
        p.drawEllipse(c, rad, rad)

        short = _short_button_name(m.button)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Sans Serif", 9 if len(short) <= 2 else 8, QFont.Weight.Bold))
        p.drawText(QRectF(c.x() - rad, c.y() - 10, rad * 2, 20), Qt.AlignmentFlag.AlignCenter, short)

        # Tiny RS dot on skill_aim buttons so user remembers to aim with Right Stick
        if is_skill:
            rs_rect = QRectF(c.x() + rad - 8, c.y() - rad - 5, 20, 12)
            p.setBrush(QBrush(QColor("#fbbf24") if pressed else QColor(15, 23, 42, 225)))
            p.setPen(QPen(QColor("#fbbf24"), 1.1))
            p.drawRoundedRect(rs_rect, 3.0, 3.0)
            p.setPen(QColor("#0f172a") if pressed else QColor("#fbbf24"))
            p.setFont(QFont("Sans Serif", 6, QFont.Weight.Bold))
            p.drawText(rs_rect, Qt.AlignmentFlag.AlignCenter, "RS")

    p.restore()

