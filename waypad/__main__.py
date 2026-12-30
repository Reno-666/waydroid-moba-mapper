"""CLI & GUI entry point for WayPad MOBA."""

from __future__ import annotations

import argparse
import logging
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from waypad import __app_name__, __version__
from waypad.config import (
    DEFAULT_PROFILES_DIR,
    Profile,
    create_default_lien_quan_profile,
    discover_profiles,
)
from waypad.engine import MobaMapperEngine
from waypad.gamepad import GamepadReaderThread, list_gamepads
from waypad.simulator import run_simulation
from waypad.uinput_touch import BaseTouchBackend, UInputTouchDevice
from waypad.waydroid_touch import WaydroidDirectTouchDevice, is_waydroid_available

REPO_ROOT = Path(__file__).resolve().parent.parent


def update_from_github(repo_dir: Path | None = None) -> tuple[bool, str]:
    """Pull latest updates from GitHub via fast-forward git pull (shared by CLI & GUI)."""
    root = repo_dir or REPO_ROOT
    if not (root / ".git").exists():
        return False, f"Thư mục {root} không phải git repo. Hãy clone lại từ GitHub để tự động cập nhật."
    try:
        res = subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=25.0,
        )
    except FileNotFoundError:
        return False, "Chưa cài lệnh 'git' trên hệ thống."
    except subprocess.TimeoutExpired:
        return False, "Quá thời gian kết nối tới GitHub (timeout 25s)."
    except OSError as exc:
        return False, f"Không thể chạy git pull: {exc}"

    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    if res.returncode != 0:
        return False, f"Cập nhật thất bại: {err or out or 'git pull trả về lỗi'}"
    if "Already up to date" in out or "Already up-to-date" in out:
        return True, f"Bạn đang dùng bản mới nhất (v{__version__})."
    first_line = out.splitlines()[-1] if out else "Đã tải bản mới nhất"
    return True, f"Đã cập nhật từ GitHub ({first_line}). Hãy khởi động lại app để áp dụng!"


def _load_profile(profile_arg: str | None) -> Profile:
    if profile_arg:
        p = Path(profile_arg)
        if p.is_file():
            return Profile.load(p)
        for stem, candidate in discover_profiles():
            if stem == profile_arg:
                return Profile.load(candidate)
        raise FileNotFoundError(f"Không tìm thấy profile: {profile_arg}")

    default_path = DEFAULT_PROFILES_DIR / "lien_quan_mobile.json"
    if default_path.is_file():
        return Profile.load(default_path)
    return create_default_lien_quan_profile()


def _create_touch_backend(
    profile: Profile,
    backend_choice: str,
    on_disconnect: Callable[[str], None] | None = None,
) -> tuple[BaseTouchBackend, str]:
    mode = backend_choice
    if mode == "auto":
        mode = profile.gamepad.touch_backend if is_waydroid_available() else "uinput"

    if mode == "waydroid":
        try:
            dev = WaydroidDirectTouchDevice(profile.viewport, on_disconnect=on_disconnect)
            return dev, f"Waydroid Direct ({dev.display_width}x{dev.display_height} -> /dev/input/wl_touch_events)"
        except Exception as exc:
            if backend_choice == "waydroid":
                raise
            print(f"[Cảnh báo] Waydroid Direct chưa sẵn sàng ({exc}), tự chuyển sang uinput...", file=sys.stderr)

    dev_ui = UInputTouchDevice(profile.viewport)
    return dev_ui, f"Linux uinput MT-B ({profile.viewport.width}x{profile.viewport.height})"


def _cmd_list_devices() -> int:
    gps = list_gamepads()
    if not gps:
        print("Không tìm thấy tay cầm nào trong /dev/input/event*.")
        print("Gợi ý: Kiểm tra kết nối tay cầm hoặc quyền truy cập nhóm 'input' (chạy ./install.sh).")
        return 0
    print(f"Tìm thấy {len(gps)} tay cầm:")
    for gp in gps:
        trig = "Analog L2/R2" if gp.has_analog_triggers else "Digital L2/R2"
        rs = "RX/RY" if gp.has_rx_ry else "D-Input/BT Z/RZ"
        print(f"  - {gp.path}: {gp.name} [{trig}, RS={rs}]")
    return 0


def _cmd_list_profiles() -> int:
    profs = discover_profiles()
    if not profs:
        print("Chưa có file profile nào.")
        return 0
    print(f"Danh sách {len(profs)} profile khả dụng:")
    for stem, path in profs:
        try:
            p = Profile.load(path)
            print(f"  - {stem:20s} | {p.name} ({path})")
        except Exception:
            print(f"  - {stem:20s} | {path}")
    return 0


def _cmd_cli(args: argparse.Namespace) -> int:
    profile = _load_profile(args.profile)
    if args.width and args.height:
        profile.viewport.desktop_width = args.width
        profile.viewport.desktop_height = args.height
        profile.viewport.width = args.width
        profile.viewport.height = args.height

    if args.no_grab:
        profile.gamepad.grab_gamepad = False
    elif args.grab:
        profile.gamepad.grab_gamepad = True

    device_path = args.device
    if not device_path:
        gps = list_gamepads()
        if not gps:
            print("Lỗi: Không tìm thấy tay cầm nào! Dùng --list-devices để kiểm tra.", file=sys.stderr)
            return 1
        device_path = gps[0].path
        print(f"Tự động chọn tay cầm: {gps[0].name} ({device_path})")

    stop_flag = [False]

    def _on_signal(signum, frame) -> None:
        stop_flag[0] = True

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    def _on_err(msg: str) -> None:
        print(f"[LỖI] {msg}", file=sys.stderr, flush=True)
        stop_flag[0] = True

    touch, backend_desc = _create_touch_backend(profile, args.backend, on_disconnect=_on_err)

    def _on_log(msg: str) -> None:
        if args.debug_events:
            print(f"[EVENT] {msg}", flush=True)

    engine = MobaMapperEngine(profile, touch, on_log=_on_log)
    engine.start_ticker()

    reader = GamepadReaderThread(
        device_path=device_path,
        settings=profile.gamepad,
        on_event=engine.handle_event,
        on_error=_on_err,
        grab=profile.gamepad.grab_gamepad,
        on_log=_on_log,
    )
    reader.start()

    print(f"=== {__app_name__} v{__version__} (CLI Mode) ===")
    print(f"Profile : {profile.name}")
    print(f"Backend : {backend_desc}")
    print(f"Grab    : {'BẬT (EVIOCGRAB)' if profile.gamepad.grab_gamepad else 'TẮT'}")
    print("Đang chạy... Giữ L1/L2/R1/R2 + xoay Analog Phải để ngắm chiêu, bấm B để hủy. Ctrl+C để dừng.")

    try:
        while not stop_flag[0]:
            time.sleep(0.1)
    finally:
        reader.stop()
        reader.join(timeout=1.0)
        engine.stop_ticker()
        engine.release_all()
        touch.close()
        print("\nĐã dừng WayPad MOBA.")
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    try:
        from PyQt6.QtWidgets import QApplication
        from waypad.gui.main_window import MainWindow
    except ImportError as exc:
        print(
            "Không thể khởi động GUI vì thiếu PyQt6. Cài đặt bằng: pip install PyQt6\n"
            "Hoặc chạy bản dòng lệnh không cần GUI: python3 -m waypad --cli",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)

    profile_path: Path | None = None
    if args.profile:
        p = Path(args.profile)
        if p.is_file():
            profile_path = p
        else:
            for stem, cand in discover_profiles():
                if stem == args.profile:
                    profile_path = cand
                    break

    win = MainWindow(initial_profile_path=profile_path)
    win.show()
    return app.exec()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="waypad-moba",
        description="WayPad MOBA — App map tay cầm chơi game MOBA trên Waydroid (kiểu ShootingPlus V3).",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument("--update", action="store_true", help="Tự động kéo bản cập nhật mới nhất từ GitHub (git pull)")
    parser.add_argument("--cli", action="store_true", help="Chạy ở chế độ dòng lệnh (không mở GUI)")
    parser.add_argument(
        "--backend",
        choices=("auto", "waydroid", "uinput"),
        default="auto",
        help="Backend bơm cảm ứng: waydroid (trực tiếp /dev/input/wl_touch_events - khuyên dùng), uinput, hoặc auto",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Chạy mô phỏng combo MOBA (LS + L1/R1/R2 xoay RS + B hủy chiêu) không cần tay cầm thật",
    )
    parser.add_argument("--debug-events", action="store_true", help="In chi tiết từng sự kiện phím & cảm ứng ra terminal")
    parser.add_argument("--list-devices", action="store_true", help="Liệt kê các tay cầm đang kết nối")
    parser.add_argument("--list-profiles", action="store_true", help="Liệt kê các profile game có sẵn")
    parser.add_argument("-p", "--profile", type=str, default=None, help="Đường dẫn hoặc tên profile JSON")
    parser.add_argument("-d", "--device", type=str, default=None, help="Đường dẫn tay cầm (vd: /dev/input/event12)")
    parser.add_argument("--width", type=int, default=None, help="Chiều rộng màn hình Waydroid")
    parser.add_argument("--height", type=int, default=None, help="Chiều cao màn hình Waydroid")
    parser.add_argument("--grab", action="store_true", help="Bật khóa độc quyền tay cầm (mặc định BẬT)")
    parser.add_argument("--no-grab", action="store_true", help="Tắt khóa độc quyền tay cầm")
    parser.add_argument("-v", "--verbose", action="store_true", help="Hiện log hệ thống chi tiết")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s [%(name)s] %(message)s",
    )

    if args.update:
        ok, msg = update_from_github()
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    if args.list_devices:
        return _cmd_list_devices()
    if args.list_profiles:
        return _cmd_list_profiles()
    if args.simulate:
        profile = _load_profile(args.profile)
        run_simulation(profile, verbose=True)
        return 0
    if args.cli:
        return _cmd_cli(args)
    return _cmd_gui(args)


if __name__ == "__main__":
    raise SystemExit(main())
