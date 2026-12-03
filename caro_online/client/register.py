"""
client/register.py
Giao diện màn hình Đăng ký tài khoản mới (Tkinter).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable


class RegisterFrame(ttk.Frame):
    """Màn hình đăng ký tài khoản Caro Online."""

    def __init__(
        self,
        parent: tk.Widget,
        get_server_addr: Callable[[], tuple[str, int]],
        on_register: Callable[[str, int, str, str], None],
        on_go_login: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._get_server_addr = get_server_addr
        self._on_register = on_register
        self._on_go_login = on_go_login

        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()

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
            text="ĐĂNG KÝ TÀI KHOẢN",
            font=("Segoe UI", 16, "bold"),
            fg="#1e293b",
            bg="#ffffff",
        ).pack(pady=(0, 4))

        tk.Label(
            card,
            text="Tên tài khoản 3-20 ký tự (chữ, số, '.', '_', '-')",
            font=("Segoe UI", 9),
            fg="#64748b",
            bg="#ffffff",
        ).pack(pady=(0, 16))

        form = tk.Frame(card, bg="#ffffff")
        form.pack(fill="x")

        tk.Label(
            form, text="Tên tài khoản:", font=("Segoe UI", 10), fg="#1e293b", bg="#ffffff"
        ).pack(anchor="w")
        ttk.Entry(form, textvariable=self.username_var, width=36, font=("Segoe UI", 10)).pack(
            fill="x", pady=(4, 10)
        )

        tk.Label(
            form, text="Mật khẩu (tối thiểu 4 ký tự):", font=("Segoe UI", 10), fg="#1e293b", bg="#ffffff"
        ).pack(anchor="w")
        ttk.Entry(form, textvariable=self.password_var, show="*", width=36, font=("Segoe UI", 10)).pack(
            fill="x", pady=(4, 10)
        )

        tk.Label(
            form, text="Nhập lại mật khẩu:", font=("Segoe UI", 10), fg="#1e293b", bg="#ffffff"
        ).pack(anchor="w")
        confirm_entry = ttk.Entry(
            form, textvariable=self.confirm_var, show="*", width=36, font=("Segoe UI", 10)
        )
        confirm_entry.pack(fill="x", pady=(4, 16))
        confirm_entry.bind("<Return>", lambda _e: self._submit())

        self._reg_btn = tk.Button(
            card,
            text="Tạo tài khoản",
            font=("Segoe UI", 10, "bold"),
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            pady=8,
            command=self._submit,
        )
        self._reg_btn.pack(fill="x", pady=(0, 10))

        tk.Button(
            card,
            text="Quay lại đăng nhập",
            font=("Segoe UI", 9, "bold"),
            fg="#2563eb",
            bg="#ffffff",
            bd=0,
            cursor="hand2",
            command=self._on_go_login,
        ).pack()

    def _submit(self) -> None:
        host, port = self._get_server_addr()
        username = self.username_var.get().strip()
        password = self.password_var.get()
        confirm = self.confirm_var.get()

        if not username or not password:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng điền đầy đủ thông tin đăng ký.")
            return
        if len(password) < 4:
            messagebox.showwarning("Mật khẩu yếu", "Mật khẩu phải có ít nhất 4 ký tự.")
            return
        if password != confirm:
            messagebox.showwarning("Không khớp", "Mật khẩu nhập lại không khớp.")
            return

        self._on_register(host, port, username, password)

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self._reg_btn.configure(state=state)
