"""
client/login.py
Giao diện màn hình Đăng nhập (Tkinter) kèm cấu hình IP/Port và nút tìm Server LAN.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable


class LoginFrame(ttk.Frame):
    """Màn hình đăng nhập tài khoản Caro Online."""

    def __init__(
        self,
        parent: tk.Widget,
        default_host: str,
        default_port: int,
        on_login: Callable[[str, int, str, str], None],
        on_go_register: Callable[[], None],
        on_discover: Callable[[], tuple[str, int] | None],
    ) -> None:
        super().__init__(parent)
        self._on_login = on_login
        self._on_go_register = on_go_register
        self._on_discover = on_discover

        self.host_var = tk.StringVar(value=default_host)
        self.port_var = tk.StringVar(value=str(default_port))
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()

        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        card = tk.Frame(
            self,
            bg="#ffffff",
            highlightbackground="#cbd5e1",
            highlightthickness=1,
            padx=32,
            pady=28,
        )
        card.grid(row=0, column=0, padx=24, pady=24)

        tk.Label(
            card,
            text="CARO ONLINE - LTM11",
            font=("Segoe UI", 18, "bold"),
            fg="#1e293b",
            bg="#ffffff",
        ).pack(pady=(0, 4))

        tk.Label(
            card,
            text="Đăng nhập để vào phòng chờ",
            font=("Segoe UI", 10),
            fg="#64748b",
            bg="#ffffff",
        ).pack(pady=(0, 18))

        # Khu vực cấu hình Server IP/Port
        srv_frame = tk.LabelFrame(
            card,
            text="Kết nối Máy chủ",
            font=("Segoe UI", 9, "bold"),
            fg="#334155",
            bg="#ffffff",
            padx=10,
            pady=8,
        )
        srv_frame.pack(fill="x", pady=(0, 14))

        tk.Label(srv_frame, text="IP:", bg="#ffffff", fg="#334155").grid(row=0, column=0, sticky="w")
        ttk.Entry(srv_frame, textvariable=self.host_var, width=16).grid(row=0, column=1, padx=(4, 10))
        tk.Label(srv_frame, text="Port:", bg="#ffffff", fg="#334155").grid(row=0, column=2, sticky="w")
        ttk.Entry(srv_frame, textvariable=self.port_var, width=7).grid(row=0, column=3, padx=(4, 8))
        ttk.Button(srv_frame, text="Tìm LAN", command=self._handle_discover).grid(row=0, column=4)

        # Thông tin tài khoản
        form = tk.Frame(card, bg="#ffffff")
        form.pack(fill="x")

        tk.Label(
            form, text="Tên tài khoản:", font=("Segoe UI", 10), fg="#1e293b", bg="#ffffff"
        ).pack(anchor="w")
        self._user_entry = ttk.Entry(form, textvariable=self.username_var, width=36, font=("Segoe UI", 10))
        self._user_entry.pack(fill="x", pady=(4, 10))

        tk.Label(
            form, text="Mật khẩu:", font=("Segoe UI", 10), fg="#1e293b", bg="#ffffff"
        ).pack(anchor="w")
        self._pass_entry = ttk.Entry(
            form, textvariable=self.password_var, show="*", width=36, font=("Segoe UI", 10)
        )
        self._pass_entry.pack(fill="x", pady=(4, 16))
        self._pass_entry.bind("<Return>", lambda _e: self._submit())

        self._login_btn = tk.Button(
            card,
            text="Đăng nhập",
            font=("Segoe UI", 10, "bold"),
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            pady=8,
            command=self._submit,
        )
        self._login_btn.pack(fill="x", pady=(0, 10))

        reg_row = tk.Frame(card, bg="#ffffff")
        reg_row.pack()
        tk.Label(reg_row, text="Chưa có tài khoản?", bg="#ffffff", fg="#475569").pack(side="left")
        tk.Button(
            reg_row,
            text="Đăng ký ngay",
            font=("Segoe UI", 9, "bold"),
            fg="#2563eb",
            bg="#ffffff",
            bd=0,
            cursor="hand2",
            command=self._on_go_register,
        ).pack(side="left", padx=(4, 0))

    def _handle_discover(self) -> None:
        found = self._on_discover()
        if found:
            host, port = found
            self.host_var.set(host)
            self.port_var.set(str(port))
            messagebox.showinfo("Tìm thấy Server", f"Đã tìm thấy máy chủ tại {host}:{port}")
        else:
            messagebox.showwarning(
                "Không tìm thấy",
                "Không tìm thấy máy chủ Caro nào trong mạng LAN. Vui lòng nhập IP thủ công.",
            )

    def _submit(self) -> None:
        host = self.host_var.get().strip()
        port_str = self.port_var.get().strip()
        username = self.username_var.get().strip()
        password = self.password_var.get()

        if not host:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng nhập địa chỉ IP máy chủ.")
            return
        try:
            port = int(port_str)
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            messagebox.showwarning("Sai cổng", "Cổng (Port) phải là số nguyên từ 1 đến 65535.")
            return

        if not username or not password:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng nhập đầy đủ tên tài khoản và mật khẩu.")
            return

        self._on_login(host, port, username, password)

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self._login_btn.configure(state=state)
