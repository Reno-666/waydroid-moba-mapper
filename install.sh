#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${APP_DIR}/.venv"

echo "=== Cài đặt WayPad MOBA ==="

# 1. Tạo Python venv và cài phụ thuộc
if [[ ! -d "${VENV_DIR}" ]]; then
  echo "[1/4] Tạo môi trường ảo Python (.venv)..."
  python3 -m venv "${VENV_DIR}"
fi

echo "[2/4] Cài đặt evdev và PyQt6..."
"${VENV_DIR}/bin/pip" install --upgrade pip
"${VENV_DIR}/bin/pip" install -e "${APP_DIR}"

# 2. Cài đặt udev rules & thêm user vào nhóm input (không cần sudo khi chạy app)
echo "[3/4] Thiết lập quyền /dev/uinput và nhóm input (sẽ hỏi mật khẩu sudo)..."
if command -v sudo >/dev/null 2>&1; then
  sudo modprobe uinput || true
  sudo cp "${APP_DIR}/udev/99-waypad-moba.rules" /etc/udev/rules.d/99-waypad-moba.rules
  sudo udevadm control --reload-rules
  sudo udevadm trigger --name-match=uinput || true
  sudo usermod -aG input "${USER}"
  echo "Đã thêm user '${USER}' vào nhóm 'input'."
else
  echo "Bỏ qua cấu hình udev vì không có sudo."
fi

# 3. Tạo launcher script chạy nhanh
echo "[4/4] Tạo file chạy nhanh run.sh và biểu tượng ứng dụng (.desktop)..."
cat > "${APP_DIR}/run.sh" <<EOF
#!/usr/bin/env bash
exec "${VENV_DIR}/bin/python" -m waypad "\$@"
EOF
chmod +x "${APP_DIR}/run.sh"

DESKTOP_DIR="${HOME}/.local/share/applications"
mkdir -p "${DESKTOP_DIR}"
cat > "${DESKTOP_DIR}/waypad-moba.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WayPad MOBA
Comment=Map tay cầm chơi game MOBA trên Waydroid (kiểu ShootingPlus V3)
Exec=${APP_DIR}/run.sh
Terminal=false
Categories=Game;Utility;
EOF

echo ""
echo "Hoàn tất cài đặt!"
echo "-> LƯU Ý: Hãy đăng xuất và đăng nhập lại (hoặc chạy 'newgrp input') để quyền /dev/uinput có hiệu lực."
echo "-> Chạy GUI       : ./run.sh"
echo "-> Chạy CLI       : ./run.sh --cli -p lien_quan_mobile"
echo "-> Chạy mô phỏng  : ./run.sh --simulate"
