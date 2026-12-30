# 🎮 WayPad MOBA — Gamepad-to-Touch Mapper cho Waydroid (Linux)

Ứng dụng map tay cầm sang cảm ứng đa điểm (tương tự **ShootingPlus V3**) thiết kế riêng cho game **MOBA trên Waydroid** (Liên Quân Mobile / Arena of Valor, LMHT: Tốc Chiến / Wild Rift, Mobile Legends: Bang Bang).

Hỗ trợ **2 cơ chế cảm ứng đa điểm 10 ngón**:
1. **Waydroid Direct (`/proc/<pid>/root/dev/input/wl_touch_events` — khuyên dùng, mặc định):** Mở trực tiếp FIFO cảm ứng của Android InputFlinger bằng chế độ **`O_WRONLY | O_NONBLOCK`** (qua helper siêu nhẹ [`waydroid_helper.py`](waypad/waydroid_helper.py)), bơm gói tin 24-byte `struct input_event` khớp 100% `wayland-hwc.cpp` — **không bao giờ treo app**, vượt qua hoàn toàn lỗi mất đa điểm khi vừa chạy vừa bấm chiêu (`waydroid#1161` / `wl_pointer`), không bị lệch tọa độ khi dùng đa màn hình.
2. **Linux `uinput` MT-B (dự phòng):** Tạo màn hình cảm ứng ảo thuần MT Protocol B ở tầng nhân Linux (`INPUT_PROP_DIRECT`, không `ABS_MT_TOUCH_MAJOR` quá ngưỡng hay `ABS_X/Y` rác).

![WayPad MOBA Studio Preview](assets/studio_preview.png)

---

## ✨ Tính năng nổi bật

- **Cơ chế ngắm chiêu chuẩn MOBA (`L1 / L2 / R1 / R2` + Analog Phải):**
  - Nhấn giữ **`L1` / `L2` / `R1` / `R2`** → chạm và giữ vào tâm nút chiêu (chờ xoay hướng, không tự tung sớm).
  - Đang giữ + gạt **Analog Phải (`RS`)** → kéo xoay hướng chiêu mượt mà (có *smart initial aim delay* ~16 ms + bước trung gian giúp game MOBA luôn nhận chế độ kéo định hướng).
  - Thả nút chiêu → nhấc ngón tay để tung chiêu chuẩn hướng.
  - Tùy chọn **Giữ hướng ngắm cuối khi nhả RS (`keep_last_aim`)** nếu tay cầm hay tự bật RS về giữa ngay lúc bạn thả chiêu.
- **Hủy chiêu mượt (`B` / nút tùy chọn):**
  - Khi đang giữ chiêu, bấm **`B`** để tự động trượt ngón tay chiêu về **vùng Hủy chiêu (`✕ HỦY`)** theo nhiều bước mượt rồi thả ra — hủy chiêu 100% không bị lỡ tung.
- **Di chuyển Analog Trái (`LS`) độc lập hoàn toàn (Slot 0):**
  - Tự động cân bằng tỉ lệ màn hình (`aspect ratio`) để vòng kéo tròn đều trên màn 16:9 / 21:9, hỗ trợ deadzone mượt và chạm tâm trước cho Joystick nổi.
  - Cấp phát slot xoay vòng (round-robin Slot 1–9) cho chiêu & đòn đánh nên **vừa di chuyển bằng `LS` vừa giữ chiêu xoay `RS` vừa bấm Tốc Biến / Đánh thường cùng lúc** không bao giờ ngắt di chuyển hay đụng ngón.
- **Khóa độc quyền tay cầm (`EVIOCGRAB` — mặc định BẬT):**
  - Ngăn Steam, Desktop hoặc chính Waydroid đọc trùng tín hiệu tay cầm và gửi nhầm sự kiện chuột/phím làm hủy cảm ứng đang giữ.
- **Giao diện kéo thả giống ShootingPlus V3 (PyQt6 — bất đồng bộ, không treo UI):**
  - Kéo thả từng nút trực tiếp trên canvas, cuộn chuột để chỉnh bán kính vòng xoay chiêu.
  - Nút **⬇ Cập nhật** ngay trên thanh công cụ để tự động kéo bản vá mới nhất từ GitHub và khởi động lại app bằng 1 click.
  - Kết nối Waydroid chạy ở luồng nền, thanh cảnh báo trực tiếp kèm nút khôi phục 1 click nếu Waydroid chưa mở.
  - **Overlay trong suốt** đè thẳng lên cửa sổ Waydroid (có cả **Chế độ Chỉnh nút** và **Chế độ Chơi xuyên chuột**).
  - Tab **📡 Test** có radar 2 cần analog, thanh lực cò L2/R2 và **Nhật ký sự kiện (Live Debug)** để chẩn đoán từng nút bấm theo thời gian thực.
- **Hỗ trợ rộng rãi các loại tay cầm:** Xbox (USB & Bluetooth `hid-microsoft`/`xpadneo`), PlayStation (DualShock 4 / DualSense), Nintendo Switch Pro, 8BitDo, Flydigi, GameSir và tay cầm D-Input — tự khóa **1 nguồn duy nhất cho mỗi cò L2/R2** để tránh xung đột `BTN_TL2` và `ABS_Z/ABS_BRAKE`.
- **3 Profile dựng sẵn:** Liên Quân Mobile, LMHT: Tốc Chiến, Mobile Legends: Bang Bang.

---

## 🕹 Bố cục phím mặc định (Liên Quân Mobile)

| Tay cầm | Chức năng | Cơ chế |
| :--- | :--- | :--- |
| **Analog Trái (`LS`)** | Di chuyển | Multi-Touch Slot 0 (độc lập) |
| **`L1`** + **Analog Phải (`RS`)** | **Chiêu 1** | Nhấn giữ → xoay RS ngắm → thả để tung |
| **`R1`** + **Analog Phải (`RS`)** | **Chiêu 2** | Nhấn giữ → xoay RS ngắm → thả để tung |
| **`R2`** + **Analog Phải (`RS`)** | **Chiêu 3 (Ulti)** | Nhấn giữ → xoay RS ngắm → thả để tung |
| **`L2`** + **Analog Phải (`RS`)** | **Phép bổ trợ (Tốc Biến...)** | Nhấn giữ → xoay RS ngắm → thả để tung |
| **`B`** | **Hủy chiêu** | Trượt chiêu đang giữ về nút ✕ Hủy |
| **`A` / `X` / `Y`** | Đánh thường / Đánh lính / Đánh trụ | Chạm / Giữ |
| **`D-Pad`** | Biến về, Hồi máu, Mua đồ nhanh, Nâng chiêu | Chạm |

*(Mọi nút đều có thể kéo thả đổi vị trí, thêm/xóa hoặc lưu thành Profile riêng cho từng tướng!)*

---

## 🚀 Cài đặt & Cập nhật (Linux)

### Cài mới tự động (khuyên dùng)
```bash
git clone https://github.com/Reno-666/waydroid-moba-mapper.git
cd waydroid-moba-mapper
chmod +x install.sh
./install.sh
```
Sau khi chạy `./install.sh`, hãy **đăng xuất và đăng nhập lại** (hoặc chạy `newgrp input`) để quyền `/dev/uinput` và nhóm `input` có hiệu lực.

### Cập nhật lên bản mới nhất từ GitHub
- **Trong giao diện Studio:** bấm thẳng nút **⬇ Cập nhật** ở góc trên rồi bấm **↻ Khởi động lại**.
- **Hoặc qua terminal:**
  ```bash
  cd waydroid-moba-mapper && git pull
  # hoặc: ./run.sh --update
  ```

### Cài thủ công với Python venv
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
sudo modprobe uinput
```

---

## ▶ Cách sử dụng

### 1. Mở giao diện Studio (giống ShootingPlus V3)
1. Mở Waydroid trước (`waydroid show-full-ui`) và vào game MOBA.
2. Chạy WayPad MOBA:
   ```bash
   ./run.sh
   # hoặc: python3 -m waypad
   ```
3. Chọn tay cầm ở góc trên trái (bấm `↻` nếu vừa kết nối Bluetooth) và chọn Profile game.
4. Trong tab **🕹 Analog**, giữ mặc định:
   - **Backend:** `Waydroid Direct (Đa điểm chuẩn 100%)`
   - **Khóa độc quyền tay cầm (`EVIOCGRAB`):** BẬT
5. Bấm **▶ BẮT ĐẦU MAP** (hệ thống sẽ hỏi mật khẩu `pkexec`/`sudo` 1 lần để mở trực tiếp `/dev/input/wl_touch_events` ở chế độ non-blocking).

### 2. Chạy chế độ dòng lệnh (CLI — siêu nhẹ, kèm debug)
```bash
./run.sh --list-devices
./run.sh --list-profiles
./run.sh --update

# Mặc định dùng Waydroid Direct + EVIOCGRAB:
./run.sh --cli -p lien_quan_mobile

# In log từng nút bấm & slot cảm ứng theo thời gian thực để kiểm tra:
./run.sh --cli -p lien_quan_mobile --debug-events

# Hoặc ép dùng backend Linux uinput:
./run.sh --cli -p lien_quan_mobile --backend uinput
```

### 3. Chạy mô phỏng kiểm tra (không cần tay cầm thật)
```bash
./run.sh --simulate -p lien_quan_mobile
```

---

## 🛠 Xử lý sự cố thường gặp

1. **Vừa di chuyển vừa nhấn chiêu bị ngắt di chuyển / chỉ nhận 1 ngón:**
   - Đảm bảo đang chạy chế độ **Waydroid Direct** (tab **🕹 Analog → Backend**) và đã mở Waydroid trước khi bấm **BẮT ĐẦU MAP**.
   - Bật **Khóa độc quyền tay cầm (chặn Steam/Desktop)** để tránh Steam hoặc Waydroid gửi sự kiện chuột song song làm Android hủy cảm ứng đa điểm.
2. **Nhấn giữ nút chiêu nhưng game tung chiêu ngay lập tức:**
   - Kiểm tra xem nút bạn bấm có đang ở chế độ `skill_aim` hay không (tab **🎯 Phím → Kiểu thao tác**).
   - Mở tab **📡 Test → Nhật ký sự kiện** (hoặc chạy `./run.sh --cli --debug-events`): khi bạn giữ `L1/L2/R1/R2`, log phải hiện `SKILL ... GIỮ -> Touch DOWN ... | chờ xoay RS` và **chỉ** hiện `SKILL ... THẢ -> Touch UP` khi bạn thật sự thả nút.
   - Nếu dùng cò analog (`L2/R2`) bị nhạy quá, giảm **Ngưỡng bấm L2/R2** xuống `0.30–0.35` trong tab **🕹 Analog**.
3. **Tay cầm Bluetooth/D-Input không nhận Analog Phải:**
   - Bật tùy chọn **Tay cầm D-Input (RS ở trục Z/RZ)** trong tab **🕹 Analog**.
4. **Dùng chế độ dự phòng `uinput` trên máy nhiều màn hình:**
   - Đặt Waydroid ở màn hình chính, hoặc dùng **Waydroid Direct** (không cần chỉnh tọa độ màn hình vì bơm thẳng vào độ phân giải Android).

---

## 🧪 Chạy bộ kiểm thử tự động

```bash
pip install -e ".[dev]"
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## 📄 Giấy phép

Phát hành theo giấy phép [MIT](LICENSE).
