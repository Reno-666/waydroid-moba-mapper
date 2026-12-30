# 🎮 WayPad MOBA — Gamepad-to-Touch Mapper cho Waydroid (Linux)

Ứng dụng map tay cầm sang cảm ứng đa điểm (tương tự **ShootingPlus V3**) thiết kế riêng cho game **MOBA trên Waydroid** (Liên Quân Mobile / Arena of Valor, LMHT: Tốc Chiến / Wild Rift, Mobile Legends: Bang Bang).

Hoạt động ở tầng nhân Linux (**`evdev` + `uinput` Multi-Touch Protocol B** với `INPUT_PROP_DIRECT`), không cần root Android, không cần ADB, độ trễ gần như bằng 0.

![WayPad MOBA Studio Preview](assets/studio_preview.png)

---

## ✨ Tính năng nổi bật

- **Cơ chế ngắm chiêu chuẩn MOBA (`L1 / L2 / R1 / R2` + Analog Phải):**
  - Nhấn giữ **`L1` / `L2` / `R1` / `R2`** $\rightarrow$ chạm vào tâm nút chiêu.
  - Đang giữ + gạt **Analog Phải (`RS`)** $\rightarrow$ kéo xoay hướng chiêu mượt mà (có *smart initial aim delay* ~12 ms để game không bỏ sót hướng kéo khi xoay nhanh).
  - Thả nút chiêu $\rightarrow$ nhấc ngón tay để tung chiêu chuẩn hướng.
- **Hủy chiêu mượt (`B` / nút tùy chọn):**
  - Khi đang giữ chiêu, bấm **`B`** để tự động trượt ngón tay chiêu về **vùng Hủy chiêu (`✕ HỦY`)** theo nhiều bước mượt rồi thả ra — hủy chiêu 100% không bị lỡ tung.
- **Di chuyển Analog Trái (`LS`) chuẩn vòng tròn:**
  - Tự động cân bằng tỉ lệ màn hình (`aspect ratio`) để vòng kéo tròn đều trên màn 16:9 / 21:9, hỗ trợ deadzone mượt và tùy chọn chạm tâm trước cho Joystick nổi.
- **Cảm ứng đa điểm thật (Multi-Touch Protocol B, 10 ngón):**
  - Cấp phát slot linh hoạt: vừa chạy bằng `LS` (Slot 0), vừa giữ chiêu `R1/R2` xoay hướng, vừa bấm **`L2` Tốc Biến** hoặc **`A` đánh thường** cùng lúc không bao giờ đụng ngón hay kẹt cảm ứng.
- **Giao diện kéo thả giống ShootingPlus V3 (PyQt6):**
  - Kéo thả từng nút trực tiếp trên canvas, cuộn chuột để chỉnh bán kính vòng xoay chiêu.
  - Nạp ảnh chụp màn hình game làm nền để căn tọa độ chuẩn từng pixel.
  - **Overlay trong suốt** đè thẳng lên cửa sổ Waydroid (có cả **Chế độ Chỉnh nút** và **Chế độ Chơi xuyên chuột**).
  - **Chế độ Demo Ngắm Chiêu** & **Test Tay cầm** trực quan (radar 2 cần analog, thanh lực cò L2/R2, điểm chạm trực tiếp).
- **Hỗ trợ rộng rãi các loại tay cầm:** Xbox, PlayStation (DualShock 4 / DualSense — tự khử trùng lặp `BTN_TL2 + ABS_Z`), Nintendo Switch Pro, Flydigi, GameSir và tay cầm Bluetooth/D-Input.
- **3 Profile dựng sẵn:** Liên Quân Mobile, LMHT: Tốc Chiến, Mobile Legends: Bang Bang.

---

## 🕹 Bố cục phím mặc định (Liên Quân Mobile)

| Tay cầm | Chức năng | Cơ chế |
| :--- | :--- | :--- |
| **Analog Trái (`LS`)** | Di chuyển | Multi-Touch Slot 0 |
| **`L1`** + **Analog Phải (`RS`)** | **Chiêu 1** | Nhấn giữ $\rightarrow$ xoay RS ngắm $\rightarrow$ thả để tung |
| **`R1`** + **Analog Phải (`RS`)** | **Chiêu 2** | Nhấn giữ $\rightarrow$ xoay RS ngắm $\rightarrow$ thả để tung |
| **`R2`** + **Analog Phải (`RS`)** | **Chiêu 3 (Ulti)** | Nhấn giữ $\rightarrow$ xoay RS ngắm $\rightarrow$ thả để tung |
| **`L2`** + **Analog Phải (`RS`)** | **Phép bổ trợ (Tốc Biến...)** | Nhấn giữ $\rightarrow$ xoay RS ngắm $\rightarrow$ thả để tung |
| **`B`** | **Hủy chiêu** | Trượt chiêu đang giữ về nút ✕ Hủy |
| **`A` / `X` / `Y`** | Đánh thường / Đánh lính / Đánh trụ | Chạm / Giữ |
| **`D-Pad`** | Biến về, Hồi máu, Mua đồ nhanh, Nâng chiêu | Chạm |

*(Mọi nút đều có thể kéo thả đổi vị trí, thêm/xóa hoặc lưu thành Profile riêng cho từng tướng!)*

---

## 🚀 Cài đặt nhanh (Linux)

### Cách 1: Cài tự động (khuyên dùng — chạy không cần `sudo`)
```bash
git clone https://github.com/Reno-666/waydroid-moba-mapper.git
cd waydroid-moba-mapper
chmod +x install.sh
./install.sh
```
Sau khi chạy `./install.sh`, hãy **đăng xuất và đăng nhập lại** (hoặc chạy `newgrp input`) để quyền `/dev/uinput` và nhóm `input` có hiệu lực.

### Cách 2: Chạy thủ công với Python venv
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
sudo modprobe uinput
```

---

## ▶ Cách sử dụng

### 1. Mở giao diện Studio (giống ShootingPlus V3)
```bash
./run.sh
# hoặc:
python3 -m waypad
```
1. Chọn tay cầm của bạn ở góc trên trái (bấm `↻` nếu vừa kết nối Bluetooth).
2. Chọn Profile game (`Liên Quân Mobile`, `LMHT: Tốc Chiến`, `MLBB`).
3. Bấm **🖼 Ảnh nền Game** để nạp ảnh chụp màn hình game hoặc bấm **🪟 Overlay Waydroid** để kéo thả nút trực tiếp trên game, rồi bấm **💾 Lưu**.
4. Bấm **▶ BẮT ĐẦU MAP** và mở Waydroid toàn màn hình để chiến!

### 2. Chạy chế độ dòng lệnh (CLI — siêu nhẹ, không cần GUI)
```bash
python3 -m waypad --list-devices
python3 -m waypad --list-profiles
python3 -m waypad --cli -p lien_quan_mobile
```

### 3. Chạy mô phỏng kiểm tra (không cần tay cầm thật)
```bash
python3 -m waypad --simulate -p lien_quan_mobile
```

---

## 💡 Lưu ý tối ưu cho Waydroid & Wayland

1. **Waydroid toàn màn hình:** Nên chạy Waydroid ở chế độ toàn màn hình (`waydroid show-full-ui`) hoặc đặt đúng kích thước màn hình trong tab **Analog & Màn hình** của app để tọa độ khớp 100%.
2. **Đa màn hình (Multi-monitor):** Wayland mặc định ánh xạ thiết bị `uinput` touchscreen lên toàn bộ vùng hiển thị hoặc màn hình chính. Nếu bạn dùng 2 màn hình:
   - Đặt Waydroid ở màn hình chính, hoặc
   - Dùng quy tắc gán output cho thiết bị `"WayPad-MOBA-Touchscreen"` trong compositor của bạn (ví dụ trên Hyprland: `device { name = waypad-moba-touchscreen; output = DP-1 }`, hoặc trên GNOME dùng `gsettings` / `xinput --map-to-output` nếu chạy XWayland).
3. **Tay cầm Bluetooth/D-Input giá rẻ:** Nếu cần Analog Phải không nhận, hãy bật tùy chọn **"Tay cầm D-Input (Analog Phải ở trục Z/RZ)"** trong tab **Analog & Màn hình**.

---

## 🧪 Chạy bộ kiểm thử tự động

```bash
pip install -e ".[dev]"
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## 📄 Giấy phép

Phát hành theo giấy phép [MIT](LICENSE).
