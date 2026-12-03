# LTM11 – CỜ CARO TRỰC TUYẾN: PHÒNG CHỜ, GHÉP CẶP VÀ NGƯỜI XEM (NHÓM 10)

Ứng dụng chơi cờ Caro trực tuyến (`15 × 15`) xây dựng theo kiến trúc **Client-Server** bằng **Python ≥ 3.12** (chỉ sử dụng thư viện chuẩn: `socket`, `threading`, `queue`, `struct`, `json`, `hashlib`, `sqlite3`, `tkinter`, `argparse`, `logging`).

---

## 1. Yêu cầu môi trường & Cài đặt

- **Python:** 3.12 trở lên (đã kiểm thử trên Python 3.14.7).
- **Thư viện:** Không cần cài đặt thư viện ngoài (chỉ dùng thư viện chuẩn Python). Kiểm tra Tkinter:
  ```powershell
  python -m tkinter
  ```

---

## 2. Cấu trúc thư mục & Chức năng từng tệp

```text
caro_online/
├── server/
│   ├── server.py           # Máy chủ TCP đa luồng (--host, --port 9010, --max-client) + UDP Discovery (8010) + Timer
│   ├── client_handler.py   # Xử lý từng Client với 2 luồng (đọc + ghi qua Queue) và MessageBuffer
│   ├── database.py         # SQLite (database/caro.db) thread-safe, băm mật khẩu PBKDF2-HMAC-SHA256
│   ├── lobby_manager.py    # Quản lý người chơi trực tuyến, trạng thái, Quick Match và mời đấu
│   ├── room_manager.py     # Quản lý phòng chơi, người chơi (X/O) và người xem (Spectator)
│   ├── game_manager.py     # Logic bàn cờ Caro 15x15 (Server-authoritative), hẹn giờ 30s, giữ bàn 60s khi rớt mạng
│   ├── chat_manager.py     # Quản lý tin nhắn chat tách biệt theo từng phòng và phòng chờ
│   └── ranking_manager.py  # Cập nhật điểm (Thắng +3, Hòa +1, Thua +0) và lịch sử trận đấu
├── client/
│   ├── main.py             # Điểm khởi chạy Client Tkinter (--host, --port, --find, --selftest)
│   ├── network.py          # TCP Client chạy luồng nền + Queue + UDP Discovery
│   ├── login.py            # Màn hình đăng nhập & cấu hình IP/Port
│   ├── register.py         # Màn hình đăng ký tài khoản
│   ├── lobby.py            # Màn hình phòng chờ, tạo/vào phòng, Quick Match, mời đấu, chat Lobby
│   ├── game_board.py       # Bàn cờ Caro 15x15 (Tkinter Canvas) cho Người chơi & Người xem
│   ├── chat.py             # Khung Chat tích hợp trong phòng và phòng chờ
│   └── ranking.py          # Màn hình Bảng xếp hạng và Lịch sử trận đấu
├── shared/
│   ├── constants.py        # Hằng số dùng chung (Port 9010, Discovery 8010, luật chơi, mã lỗi)
│   └── protocol.py         # Giao thức đóng khung TCP 4-byte (!I) + UTF-8 JSON và kiểm tra dữ liệu
├── database/
│   └── caro.db             # CSDL SQLite (tự tạo khi chạy Server lần đầu)
├── tests/
│   ├── run_all_tests.py    # Bộ kiểm thử tự động tổng hợp
│   ├── experiment_50_rooms.py # Thí nghiệm 50 bàn tự chơi (100 client) đo độ trễ MOVE -> MOVED
│   └── test_stage*.py      # Các bộ kiểm thử theo từng giai đoạn
└── requirements.txt
```

---

## 3. Lệnh chạy chương trình (trong thư mục `caro_online/`)

### Chạy Server
```powershell
cd caro_online
python -m server.server --host 0.0.0.0 --port 9010
```

### Chạy Client (Giao diện Tkinter)
```powershell
cd caro_online
python -m client.main --host 127.0.0.1 --port 9010
```
Hoặc tự tìm Server trong mạng LAN:
```powershell
python -m client.main --find
```
Kiểm tra phần mạng không cần giao diện (`--selftest`):
```powershell
python -m client.network --host 127.0.0.1 --port 9010 --selftest
```

### Chạy bộ kiểm thử tự động & thí nghiệm
```powershell
cd caro_online
python -m tests.run_all_tests --host 127.0.0.1 --port 9010
python -m tests.experiment_50_rooms --rooms 50 --moves 10
```

---

## 4. Hướng dẫn chạy trên nhiều máy tính (2–3 máy qua LAN & Internet)

### 4.1. Chơi trên 1 máy (Thử nghiệm nhanh)
Mở 2–3 cửa sổ Terminal trong thư mục `caro_online/`:
- **Terminal 1 (Server):**
  ```powershell
  python -m server.server --host 0.0.0.0 --port 9010
  ```
- **Terminal 2 (Người chơi 1):**
  ```powershell
  python -m client.main --host 127.0.0.1 --port 9010
  ```
- **Terminal 3 (Người chơi 2 / Người xem):**
  ```powershell
  python -m client.main --host 127.0.0.1 --port 9010
  ```
  *(Mỗi cửa sổ đăng ký 1 tài khoản khác nhau, đăng nhập rồi bấm **Chơi nhanh** hoặc **Tạo phòng / Vào chơi / Vào xem**).*

### 4.2. Chơi trên nhiều máy trong cùng mạng LAN (Wi-Fi / Ethernet)
1. **Trên Máy 1 (Máy chạy Server):**
   - Kiểm tra IPv4 LAN của máy bằng lệnh:
     ```powershell
     ipconfig
     ```
     *(Ghi lại địa chỉ `IPv4 Address`, ví dụ `192.168.1.15`).*
   - Mở cổng Windows Firewall (chạy PowerShell với quyền Administrator nếu máy khác không kết nối được):
     ```powershell
     netsh advfirewall firewall add rule name="CaroServerTCP" dir=in action=allow protocol=TCP localport=9010
     netsh advfirewall firewall add rule name="CaroServerUDP" dir=in action=allow protocol=UDP localport=8010
     ```
   - Chạy Server:
     ```powershell
     python -m server.server --host 0.0.0.0 --port 9010
     ```
   - Nếu muốn chơi ngay trên Máy 1, mở thêm một Terminal và chạy:
     ```powershell
     python -m client.main --host 127.0.0.1 --port 9010
     ```
2. **Trên Máy 2 và Máy 3 (Người chơi 2 / Người xem):**
   - Chép thư mục `caro_online/` sang máy đó (cài sẵn Python ≥ 3.12).
   - Chạy Client bằng một trong hai cách:
     - **Tìm Server tự động trong LAN:**
       ```powershell
       python -m client.main --find
       ```
       *(Hoặc mở `python -m client.main` rồi bấm nút **Tìm LAN** trên màn hình Đăng nhập).*
     - **Nhập trực tiếp IP của Máy 1:**
       ```powershell
       python -m client.main --host 192.168.1.15 --port 9010
       ```
   - Đăng ký tài khoản riêng trên từng máy, đăng nhập và bắt đầu ghép cặp / tạo phòng / vào xem.

### 4.3. Kết nối qua Internet (Khác mạng)
- **Cách 1 (VPN LAN ảo – Khuyên dùng khi demo):** Cài đặt **Tailscale** hoặc **ZeroTier** trên máy Server và các máy Client để tạo mạng LAN ảo, sau đó kết nối bằng IP ảo của máy Server trên cổng `9010`:
  ```powershell
  python -m client.main --host <IP_ảo_Tailscale_của_Server> --port 9010
  ```
- **Cách 2 (Port Forwarding trên Router):** Mở NAT/Port Forwarding cổng **TCP `9010`** trên Router trỏ về IP LAN của máy Server; các máy Client ở xa kết nối tới **Public IP** của máy Server.
