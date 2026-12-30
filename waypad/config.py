"""Configuration models, coordinate math, and JSON profile persistence for WayPad MOBA."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

ActionType = Literal["skill_aim", "tap", "cancel", "turbo_tap"]
TouchBackendMode = Literal["waydroid", "uinput"]

DEFAULT_PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"
USER_CONFIG_DIR = Path.home() / ".config" / "waypad-moba"
USER_PROFILES_DIR = USER_CONFIG_DIR / "profiles"

# Standard logical button names understood by the gamepad parser and GUI
LOGICAL_BUTTONS: list[str] = [
    "L1",
    "L2",
    "R1",
    "R2",
    "A",
    "B",
    "X",
    "Y",
    "L3",
    "R3",
    "DPAD_UP",
    "DPAD_DOWN",
    "DPAD_LEFT",
    "DPAD_RIGHT",
    "SELECT",
    "START",
]

BUTTON_BADGE_COLORS: dict[str, str] = {
    "L1": "#38bdf8",       # Sky blue
    "L2": "#a855f7",       # Purple
    "R1": "#22c55e",       # Green
    "R2": "#f97316",       # Orange (Ult)
    "A": "#ef4444",        # Red (Basic Attack)
    "B": "#f43f5e",        # Rose (Cancel)
    "X": "#3b82f6",        # Blue
    "Y": "#eab308",        # Yellow
    "L3": "#14b8a6",
    "R3": "#ec4899",
    "DPAD_UP": "#64748b",
    "DPAD_DOWN": "#64748b",
    "DPAD_LEFT": "#64748b",
    "DPAD_RIGHT": "#64748b",
    "SELECT": "#94a3b8",
    "START": "#94a3b8",
}


@dataclass
class ViewportConfig:
    """Maps normalized [0..1] game canvas coordinates into display/uinput space.

    For fullscreen Waydroid on a single monitor, keep defaults (0, 0, screen_w, screen_h).
    For windowed Waydroid or multi-monitor setups in uinput mode, set offset_x/y and
    width/height to the Waydroid window rectangle inside desktop_width x desktop_height.
    In Waydroid Direct mode (/dev/input/wl_touch_events), normalized [0..1] maps straight
    into Android's exact display_width x display_height regardless of window position!
    """

    desktop_width: int = 1920
    desktop_height: int = 1080
    offset_x: int = 0
    offset_y: int = 0
    width: int = 1920
    height: int = 1080

    @property
    def aspect_ratio(self) -> float:
        if self.height <= 0:
            return 16.0 / 9.0
        return self.width / self.height

    def norm_to_uinput(self, nx: float, ny: float, abs_max: int = 32767) -> tuple[int, int]:
        """Convert normalized game-viewport coordinates [0..1] to uinput [0..abs_max]."""
        nx = max(0.0, min(1.0, nx))
        ny = max(0.0, min(1.0, ny))
        px = self.offset_x + nx * self.width
        py = self.offset_y + ny * self.height
        dw = max(1, self.desktop_width)
        dh = max(1, self.desktop_height)
        ux = int(round(max(0.0, min(1.0, px / dw)) * abs_max))
        uy = int(round(max(0.0, min(1.0, py / dh)) * abs_max))
        return ux, uy

    def norm_to_pixels(self, nx: float, ny: float) -> tuple[float, float]:
        """Convert normalized game-viewport coordinates [0..1] to screen pixels."""
        return (
            self.offset_x + max(0.0, min(1.0, nx)) * self.width,
            self.offset_y + max(0.0, min(1.0, ny)) * self.height,
        )

    def offset_by_radius(
        self,
        cx: float,
        cy: float,
        dx: float,
        dy: float,
        radius_norm_h: float,
    ) -> tuple[float, float]:
        """Offset (cx, cy) by vector (dx, dy) with a circular screen radius expressed as a fraction of viewport height."""
        ar = self.aspect_ratio
        rx = radius_norm_h / ar
        ry = radius_norm_h
        tx = max(0.0, min(1.0, cx + dx * rx))
        ty = max(0.0, min(1.0, cy + dy * ry))
        return tx, ty


@dataclass
class JoystickConfig:
    """Left Analog Stick -> MOBA virtual movement D-pad."""

    enabled: bool = True
    x: float = 0.165          # Normalized [0..1] X center
    y: float = 0.775          # Normalized [0..1] Y center
    radius: float = 0.13      # Radius as fraction of screen height (keeps circle round)
    deadzone: float = 0.10    # Inner radial deadzone [0..0.9]
    curve: float = 1.0        # Response curve exponent (1.0 = linear, >1.0 = finer near center)
    initial_touch_center: bool = True  # Touch center first before dragging (helps floating joysticks)


@dataclass
class CameraPanConfig:
    """Optional Right Analog Stick camera pan when no skill is currently held."""

    enabled: bool = False
    x: float = 0.68
    y: float = 0.36
    radius: float = 0.18
    deadzone: float = 0.22


@dataclass
class CancelZoneConfig:
    """Target coordinates where held skills are dragged to cancel casting."""

    x: float = 0.905
    y: float = 0.165
    slide_steps: int = 3
    slide_duration_ms: int = 18
    hold_before_release_ms: int = 12


@dataclass
class ButtonMapping:
    """A single mapped gamepad button -> screen touch action."""

    button: str                          # Logical button e.g. L1, L2, R1, R2, A, B, X, Y...
    label: str                           # Human-readable Vietnamese/English name e.g. "Chiêu 1"
    action: ActionType = "tap"           # skill_aim | tap | cancel | turbo_tap
    x: float = 0.5                       # Normalized X [0..1]
    y: float = 0.5                       # Normalized Y [0..1]
    aim_radius: float = 0.17             # Aim drag radius (fraction of height) for skill_aim
    aim_deadzone: float = 0.09           # Right-stick deadzone for this skill
    aim_curve: float = 1.0               # Aim response curve
    aim_start_delay_ms: int = 6          # Short delay between skill DOWN and first RS drag
    turbo_hz: float = 8.0                # Tap frequency when action == "turbo_tap"
    invert_aim_y: bool = False           # Invert vertical aim if desired
    keep_last_aim: bool = False          # Keep last aimed vector if RS relaxes back into deadzone
    color: str = ""                      # Hex color in UI (empty -> default by button)

    @property
    def display_color(self) -> str:
        return self.color or BUTTON_BADGE_COLORS.get(self.button, "#60a5fa")


@dataclass
class GamepadSettings:
    """Gamepad hardware, trigger calibration & backend parameters."""

    trigger_press_threshold: float = 0.20     # Snappy hair-trigger L2/R2 press threshold [0..1]
    trigger_release_threshold: float = 0.08   # L2/R2 hysteresis release threshold
    right_stick_deadzone: float = 0.09        # Global fallback RS deadzone
    swap_dinput_right_stick: bool = False     # For D-Input pads mapping RS to ABS_Z/ABS_RZ
    grab_gamepad: bool = True                 # Exclusive EVIOCGRAB (prevents Steam/Waydroid double-input!)
    touch_backend: TouchBackendMode = "waydroid"  # "waydroid" (direct FIFO) or "uinput" (Wayland virtual touch)
    show_hud_on_start: bool = True            # Auto-show click-through button HUD overlay when starting mapper
    overlay_opacity: float = 0.78             # Crisp HUD overlay opacity in Play Mode
    poll_rate_hz: int = 250                   # High-frequency 250Hz tick rate (4ms) for snappy MOBA controls


def _filter_dataclass_kwargs(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    valid = set(cls.__dataclass_fields__.keys())
    return {k: v for k, v in data.items() if k in valid}


@dataclass
class Profile:
    """Complete MOBA mapping profile (ShootingPlus V3 equivalent)."""

    name: str
    game: str = "MOBA"
    description: str = ""
    background_image: str = ""
    viewport: ViewportConfig = field(default_factory=ViewportConfig)
    joystick: JoystickConfig = field(default_factory=JoystickConfig)
    camera_pan: CameraPanConfig = field(default_factory=CameraPanConfig)
    cancel_zone: CancelZoneConfig = field(default_factory=CancelZoneConfig)
    gamepad: GamepadSettings = field(default_factory=GamepadSettings)
    mappings: list[ButtonMapping] = field(default_factory=list)

    def get_mapping(self, button: str) -> ButtonMapping | None:
        for m in self.mappings:
            if m.button == button:
                return m
        return None

    def set_mapping(self, mapping: ButtonMapping) -> None:
        for i, existing in enumerate(self.mappings):
            if existing.button == mapping.button:
                self.mappings[i] = mapping
                return
        self.mappings.append(mapping)

    def remove_mapping(self, button: str) -> bool:
        before = len(self.mappings)
        self.mappings = [m for m in self.mappings if m.button != button]
        return len(self.mappings) < before

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        viewport = ViewportConfig(**_filter_dataclass_kwargs(ViewportConfig, data.get("viewport", {})))
        joystick = JoystickConfig(**_filter_dataclass_kwargs(JoystickConfig, data.get("joystick", {})))
        camera_pan = CameraPanConfig(**_filter_dataclass_kwargs(CameraPanConfig, data.get("camera_pan", {})))
        cancel_zone = CancelZoneConfig(**_filter_dataclass_kwargs(CancelZoneConfig, data.get("cancel_zone", {})))
        gamepad = GamepadSettings(**_filter_dataclass_kwargs(GamepadSettings, data.get("gamepad", {})))
        mappings = [
            ButtonMapping(**_filter_dataclass_kwargs(ButtonMapping, m))
            for m in data.get("mappings", [])
        ]
        return cls(
            name=data.get("name", "Custom Profile"),
            game=data.get("game", "MOBA"),
            description=data.get("description", ""),
            background_image=data.get("background_image", ""),
            viewport=viewport,
            joystick=joystick,
            camera_pan=camera_pan,
            cancel_zone=cancel_zone,
            gamepad=gamepad,
            mappings=mappings,
        )

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)


def create_default_lien_quan_profile() -> Profile:
    """Default preset for Liên Quân Mobile (Arena of Valor) 16:9."""
    return Profile(
        name="Liên Quân Mobile (AoV)",
        game="Liên Quân Mobile",
        description="L1/R1/R2 giữ chiêu 1-2-3 + Analog phải xoay chiêu, L2 phép bổ trợ, B hủy chiêu, A đánh thường.",
        joystick=JoystickConfig(enabled=True, x=0.165, y=0.775, radius=0.135, deadzone=0.14),
        camera_pan=CameraPanConfig(enabled=False, x=0.66, y=0.34, radius=0.18, deadzone=0.22),
        cancel_zone=CancelZoneConfig(x=0.905, y=0.165),
        mappings=[
            ButtonMapping("L1", "Chiêu 1", "skill_aim", x=0.760, y=0.820, aim_radius=0.175),
            ButtonMapping("R1", "Chiêu 2", "skill_aim", x=0.815, y=0.665, aim_radius=0.175),
            ButtonMapping("R2", "Chiêu 3 (Ulti)", "skill_aim", x=0.900, y=0.555, aim_radius=0.185),
            ButtonMapping("L2", "Phép bổ trợ", "skill_aim", x=0.675, y=0.865, aim_radius=0.160),
            ButtonMapping("A", "Đánh thường", "tap", x=0.900, y=0.825),
            ButtonMapping("X", "Đánh lính", "tap", x=0.835, y=0.905),
            ButtonMapping("Y", "Đánh trụ", "tap", x=0.950, y=0.695),
            ButtonMapping("B", "Hủy chiêu", "cancel", x=0.905, y=0.165),
            ButtonMapping("DPAD_LEFT", "Biến về", "tap", x=0.545, y=0.885),
            ButtonMapping("DPAD_DOWN", "Hồi máu", "tap", x=0.610, y=0.885),
            ButtonMapping("DPAD_UP", "Mua đồ nhanh", "tap", x=0.125, y=0.385),
            ButtonMapping("DPAD_RIGHT", "Nâng chiêu 1", "tap", x=0.715, y=0.740),
            ButtonMapping("SELECT", "Bảng điểm", "tap", x=0.815, y=0.055),
            ButtonMapping("START", "Cài đặt", "tap", x=0.960, y=0.055),
        ],
    )


def discover_profiles() -> list[tuple[str, Path]]:
    """Return all available JSON profiles from user config dir and bundled presets."""
    found: dict[str, Path] = {}
    for folder in (DEFAULT_PROFILES_DIR, USER_PROFILES_DIR):
        if folder.is_dir():
            for p in sorted(folder.glob("*.json")):
                found[p.stem] = p
    return sorted(found.items(), key=lambda item: item[0])
