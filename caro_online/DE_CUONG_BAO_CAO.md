# ĐỀ CƯƠNG BÁO CÁO & ĐẶC TẢ GIAO THỨC ĐỒ ÁN MÔN HỌC
**Học phần:** Lập trình mạng (Network Programming) – HK1 2026–2027  
**Nhóm thực hiện:** Nhóm 10  
**Đề tài:** **LTM11 – Cờ Caro Trực Tuyến: Phòng chờ, Ghép cặp và Người xem**  
**Ngôn ngữ & Công nghệ:** Python 3.14.7 (chỉ dùng thư viện chuẩn: `socket`, `threading`, `queue`, `struct`, `json`, `hashlib`, `sqlite3`, `tkinter`, `argparse`, `logging`).

---

## CHƯƠNG 1. GIỚI THIỆU ĐỀ TÀI & PHẠM VI

### 1.1. Mục tiêu đề tài
Xây dựng ứng dụng chơi cờ Caro trực tuyến (`15 × 15`) theo mô hình **Client–Server** cho phép nhiều người dùng kết nối qua mạng LAN hoặc Internet để đăng ký/đăng nhập, vào phòng chờ, tạo phòng, ghép cặp ngẫu nhiên (**Quick Match**) hoặc mời đấu trực tiếp, chơi Caro theo luật chuẩn có giới hạn thời gian mỗi lượt, xem trận đấu trực tiếp (**Spectator**), trò chuyện theo phòng (**Chat**) và theo dõi bảng xếp hạng (**Ranking**).

### 1.2. Phạm vi chức năng (theo yêu cầu LTM11)
- **Tài khoản:** Đăng ký, đăng nhập (`PBKDF2-HMAC-SHA256` + muối 16 byte), chặn đăng nhập trùng tài khoản cùng lúc.
- **Phòng chờ & Ghép cặp:** Danh sách người chơi trực tuyến và trạng thái (`IDLE`, `IN_QUEUE`, `IN_ROOM`, `PLAYING`, `SPECTATING`), danh sách phòng (số người chơi, số người xem), mời đấu, ghép cặp ngẫu nhiên (**Quick Match**), tự hủy lời mời chéo khi đã vào bàn.
- **Trò chơi Caro 15×15 (Server-authoritative):** Kiểm tra lượt, ô trống, thắng 5 quân liên tiếp theo 4 hướng hoặc hòa; đồng hồ lượt **30 giây**; giữ bàn **60 giây** chờ người chơi rớt mạng vào lại; xin hòa, đầu hàng, chơi lại.
- **Người xem (Spectator):** Vào giữa ván nhận đủ các nước đã đi, theo dõi nước đi mới và kết quả theo thời gian thực, bị chặn đánh quân ở cả Client và Server.
- **Trò chuyện (Chat):** Chat riêng từng phòng (người chơi + người xem đều đọc/gửi được, không lọt sang phòng khác) và chat phòng chờ (Lobby).
- **Bảng xếp hạng & Lịch sử:** Thắng `+3`, Hòa `+1`, Thua `+0`, lưu bền trong SQLite (`database/caro.db`).

---

## CHƯƠNG 2. ĐẶC TẢ GIAO THỨC TẦNG ỨNG DỤNG

### 2.1. Giao vận, Cổng và Đóng khung thông điệp
- **Giao thức giao vận:**
  - **TCP (cổng `9010` = `9000 + 10`):** Kênh điều khiển và dữ liệu chính vì yêu cầu tin cậy, đúng thứ tự cho đăng nhập, nước đi, chat và đồng bộ bàn cờ.
  - **UDP Broadcast (cổng `8010` = `8000 + 10`):** Dùng để Client tự động tìm Server trong mạng LAN (`CARO_LTM11_DISCOVER` $\rightarrow$ `CARO_LTM11_HERE|<port>`).
- **Đóng khung (Framing):** Tiền tố độ dài 4 byte Big-Endian (`struct.Struct("!I")`) + chuỗi JSON mã hóa UTF-8, giới hạn tối đa `65536` byte (`64 KB`). Dùng `MessageBuffer` để cắt đúng từng thông điệp khi `recv()` bị cắt gói hoặc dính gói.

### 2.2. Bảng các thông điệp chính

| Tên thông điệp | Hướng | Payload chính | Ý nghĩa |
| :--- | :--- | :--- | :--- |
| `WELCOME` | S $\rightarrow$ C | `{client_id, message}` | Chào mừng khi vừa kết nối TCP |
| `PING` / `PONG` | C $\leftrightarrow$ S | `{ts}` | Nhịp tim giữ kết nối, phát hiện mất mạng |
| `QUIT` | C $\rightarrow$ S | `{}` | Đóng kết nối chủ động |
| `REGISTER` / `REGISTER_OK` | C $\leftrightarrow$ S | `{username, password}` | Đăng ký tài khoản mới |
| `LOGIN` / `LOGIN_OK` | C $\leftrightarrow$ S | `{username, password}` / `{user}` | Đăng nhập và trả thông tin tài khoản |
| `LOGOUT` | C $\leftrightarrow$ S | `{}` | Đăng xuất |
| `LOBBY_STATE` | S $\rightarrow$ C | `{players, rooms}` | Cập nhật danh sách người chơi & phòng |
| `CREATE_ROOM` / `JOIN_ROOM` / `WATCH_ROOM` / `LEAVE_ROOM` | C $\rightarrow$ S | `{room_name}` / `{room_id}` | Tạo phòng, vào chơi, vào xem, rời phòng |
| `ROOM_STATE` | S $\rightarrow$ C | `{room}` | Trạng thái chi tiết của phòng hiện tại |
| `QUICK_MATCH` / `CANCEL_QUICK_MATCH` | C $\rightarrow$ S | `{}` | Vào / hủy hàng đợi ghép cặp ngẫu nhiên |
| `INVITE` / `INVITE_ACCEPT` / `INVITE_DECLINE` | C $\leftrightarrow$ S | `{target}` / `{from}` | Mời đấu và phản hồi lời mời |
| `GAME_START` | S $\rightarrow$ C | `{room, game}` | Bắt đầu ván hoặc đồng bộ cho người xem / người vào lại |
| `MOVE` / `MOVED` | C $\leftrightarrow$ S | `{row, col}` / `{row, col, symbol, next_turn, turn_remaining}` | Gửi nước đi và phát kết quả hợp lệ |
| `DRAW_OFFER` / `DRAW_RESPONSE` / `RESIGN` / `REMATCH_REQUEST` | C $\leftrightarrow$ S | `{accept}` / `{}` | Xin hòa, đầu hàng, xin chơi lại |
| `GAME_END` | S $\rightarrow$ C | `{winner, winner_name, end_reason, winning_cells, updated_scores}` | Kết thúc ván và cập nhật điểm |
| `PLAYER_DISCONNECTED` / `PLAYER_RECONNECTED` | S $\rightarrow$ C | `{username, grace_seconds}` | Thông báo rớt mạng / quay lại trong 60 giây |
| `CHAT_SEND` / `CHAT_MSG` | C $\leftrightarrow$ S | `{channel, text}` / `{channel, sender, text, time}` | Gửi và nhận tin nhắn phòng / Lobby |
| `GET_RANKING` / `RANKING_DATA` | C $\leftrightarrow$ S | `{}` / `{leaderboard, recent_matches}` | Lấy bảng xếp hạng & lịch sử trận đấu |
| `ERROR` | S $\rightarrow$ C | `{code, message}` | Thông báo lỗi chuẩn hóa |

### 2.3. Bảng mã lỗi
- `ERR_INVALID_FORMAT`: Sai định dạng JSON, tên tài khoản, mật khẩu hoặc tọa độ.
- `ERR_UNKNOWN_CMD`: Lệnh không tồn tại.
- `ERR_NOT_AUTHENTICATED`: Gửi lệnh nghiệp vụ khi chưa đăng nhập.
- `ERR_ALREADY_LOGGED_IN`: Tài khoản đang đăng nhập ở nơi khác.
- `ERR_AUTH_FAILED`: Sai tên tài khoản hoặc mật khẩu.
- `ERR_USERNAME_EXISTS`: Tên tài khoản đã tồn tại khi đăng ký.
- `ERR_INVALID_STATE`: Thao tác sai trạng thái (ví dụ đang chơi lại bấm Quick Match).
- `ERR_ROOM_NOT_FOUND` / `ERR_ROOM_FULL`: Phòng không tồn tại hoặc đã đủ 2 người.
- `ERR_INVALID_MOVE` / `ERR_NOT_YOUR_TURN`: Ô đã có quân, ngoài bàn cờ hoặc sai lượt.
- `ERR_FORBIDDEN`: Người xem cố tình gửi nước đi hoặc thao tác của người chơi.
- `ERR_SERVER_FULL`: Vượt quá giới hạn `--max-client`.

### 2.4. Kịch bản trao đổi tiêu biểu
1. **Kịch bản hợp lệ (Chơi & Thắng):** `LOGIN` $\rightarrow$ `LOGIN_OK` $\rightarrow$ `QUICK_MATCH` (2 client) $\rightarrow$ `GAME_START` $\rightarrow$ chuỗi `MOVE`/`MOVED` luân phiên $\rightarrow$ `GAME_END` (`FIVE_IN_ROW`, cập nhật điểm `+3`).
2. **Kịch bản lỗi (Người xem đánh quân / Sai lượt):** Người xem gửi `MOVE` $\rightarrow$ Server kiểm tra vai trò $\rightarrow$ trả `ERROR (ERR_FORBIDDEN)` và không thay đổi bàn cờ.
3. **Kịch bản mất kết nối giữa ván:** Client X đứt TCP $\rightarrow$ Server phát `PLAYER_DISCONNECTED` (`grace_seconds=60`) $\rightarrow$ nếu Client X `LOGIN` lại trong 60s, nhận `GAME_START` để chơi tiếp; nếu quá 60s, `GameTimer` xử thắng cho O (`DISCONNECT_TIMEOUT`).

---

## CHƯƠNG 3. THIẾT KẾ HỆ THỐNG

### 3.1. Kiến trúc & Mô hình Server
- **Mô hình Server:** Đa luồng (**mỗi Client 2 luồng + `Queue`** trong `server/client_handler.py`): một luồng đọc (`_read_loop`) và một luồng ghi (`_write_loop`) lấy gói tin từ `queue.Queue(maxsize=256)`. Lý do chọn: dễ tích hợp với `threading.RLock` cho các bộ quản lý trạng thái (`LobbyManager`, `RoomManager`, `GameManager`), đồng thời cách ly Client đọc chậm (hàng đợi đầy sẽ tự ngắt Client đó mà không làm nghẽn các Client khác).
- **Cơ sở dữ liệu SQLite (`database/caro.db`):** Bảng `users` (`id`, `username`, `password_hash`, `score`, `wins`, `losses`, `draws`, `created_at`) và bảng `matches` (`id`, `player_x`, `player_o`, `winner`, `end_reason`, `moves_count`, `played_at`).
- **Kiến trúc Client (`tkinter`):** Luồng mạng (`client/network.py`) nhận dữ liệu và đẩy vào `incoming_queue`; luồng giao diện chính dùng `root.after(50, ...)` để đọc `Queue` và cập nhật các màn hình (`LoginFrame`, `RegisterFrame`, `LobbyFrame`, `GameBoardFrame`, `ChatFrame`, `RankingFrame`).

---

## CHƯƠNG 4. CÀI ĐẶT & GIẢI QUYẾT ĐIỂM KHÓ

1. **Server làm trọng tài duy nhất:** Lớp thuần `CaroBoard` (`server/game_manager.py`) kiểm tra toàn bộ luật chơi không phụ thuộc socket; Client chỉ vẽ quân khi nhận `MOVED` từ Server.
2. **Đồng hồ lượt 30 giây & giữ bàn 60 giây:** Luồng nền `GameTimer` quét mỗi `0.5` giây bằng `time.monotonic()` và dùng chung `RLock` với `make_move()` để không xử thua nhầm nước đi vừa tới.
3. **Chống ghép cặp chéo:** `LobbyManager` xử lý `quick_match`, `invite_player`, `accept_invite` trong cùng một `RLock`; khi một người vào bàn, mọi lời mời còn lại liên quan đến người đó tự động bị hủy.

---

## CHƯƠNG 5. KIỂM THỬ & THÍ NGHIỆM

### 5.1. Bộ kiểm thử tự động (`python -m tests.run_all_tests --host 127.0.0.1 --port 9010`)
- Tổng cộng **13/13 ca kiểm thử đạt (`0 SAI`)**:
  - Đóng khung TCP (cắt gói, dính gói, vượt giới hạn, UTF-8/JSON hỏng).
  - Đa Client đồng thời, `--max-client`, UDP Discovery, ngắt kết nối đột ngột.
  - Băm mật khẩu `PBKDF2-HMAC-SHA256`, đăng ký, đăng nhập, chặn trùng phiên.
  - Phòng chờ, tạo/vào phòng, người xem, Quick Match, mời đấu & hủy lời mời chéo.
  - Luật Caro 15×15 (thắng 4 hướng, mép bàn, hòa đầy bàn, chặn sai lượt/ô trùng/ngoài biên).
  - Người xem vào giữa ván và bị chặn đánh quân (`ERR_FORBIDDEN`).
  - Hết giờ lượt đi (`TURN_TIMEOUT`) và rớt mạng vào lại trong thời gian ân hạn.
  - Chat cách ly theo phòng & Bảng xếp hạng lưu bền SQLite qua lần khởi động lại Server.

### 5.2. Kết quả thí nghiệm bắt buộc (`python -m tests.experiment_50_rooms --rooms 50 --moves 10`)
- **Môi trường đo:** Windows 11 (AMD64), 8 lõi CPU, Python 3.14.7, Loopback `127.0.0.1` (TCP).
- **Quy mô:** 50 bàn chơi song song (100 Client giả lập), tổng 500 nước đi.
- **Kết quả:** Tổng thời gian `2.411 s` | Thông lượng `207.4 nước/giây` | Độ trễ `MOVE -> MOVED`: **Min `0.400 ms`**, **Trung bình `7.609 ms`**, **P95 `15.809 ms`**, **Max `27.438 ms`**.

---

## CHƯƠNG 6. HƯỚNG DẪN CÀI ĐẶT & KẾT LUẬN
- Xem chi tiết lệnh chạy, cấu hình Firewall và kết nối nhiều máy qua LAN/Internet tại `README.md`.

---

## PHỤ LỤC: BẢNG PHÂN CÔNG NHÓM 10 (MẪU ĐIỀN TÊN THÀNH VIÊN)

| STT | Họ và tên / MSSV | Chức năng phụ trách (Giao thức – Server – Giao diện – Kiểm thử) | Tỉ lệ đóng góp (%) |
| :---: | :--- | :--- | :---: |
| 1 | Thành viên 1 (Nhóm trưởng) | Giao thức `protocol.py`, `server.py`, `client_handler.py`, `network.py` | 20% |
| 2 | Thành viên 2 | Hệ thống tài khoản: `database.py`, `login.py`, `register.py`, kiểm thử Auth | 20% |
| 3 | Thành viên 3 | Phòng chờ & Ghép cặp: `lobby_manager.py`, `room_manager.py`, `lobby.py` | 20% |
| 4 | Thành viên 4 | Bàn cờ Caro 15×15 & Người xem: `game_manager.py`, `game_board.py`, thí nghiệm 50 bàn | 20% |
| 5 | Thành viên 5 | Hệ thống Chat & Xếp hạng: `chat_manager.py`, `ranking_manager.py`, `chat.py`, `ranking.py`, `README.md` | 20% |

**Khai báo sử dụng công cụ AI:** Nhóm có sử dụng trợ lý lập trình AI để tham khảo cấu trúc mã nguồn, viết bộ kiểm thử tự động và rà soát lỗi; toàn bộ thành viên đã kiểm tra, chạy thử và nắm rõ phần mã nguồn mình phụ trách.
