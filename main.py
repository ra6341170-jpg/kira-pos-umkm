import os
import platform
import re
import sqlite3
import tkinter as tk
from datetime import datetime
from math import isfinite
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from PIL import Image, ImageDraw, ImageTk

from database import DEFAULT_DB_PATH, DatabaseManager, calculate_discount_amount
from utils_barcode_receipt import (
    BASE_DIR,
    find_logo_path,
    format_rupiah,
    generate_barcode_image,
    generate_receipt_pdf,
    open_pdf_file,
)
from utils_excel import (
    create_product_import_template,
    export_sales_report_excel,
    parse_product_import_excel,
)

ctk.set_appearance_mode("Light")
ctk.set_default_color_theme("green")

# Palet Warna Identitas Sesuai Logo (Hijau & Oranye)
BRAND_GREEN = "#1B7339"
BRAND_GREEN_HOVER = "#14562B"
BRAND_ORANGE = "#F26513"
BRAND_ORANGE_HOVER = "#D4520A"


def load_rounded_logo(size: Tuple[int, int] = (88, 88), radius: int = 18) -> Optional[ctk.CTkImage]:
    """Memuat assets/logo.png dan memotong sudutnya agar membulat halus."""
    logo_path = find_logo_path()
    if not logo_path:
        return None
    try:
        img = Image.open(logo_path).convert("RGBA")
        logo_bounds = img.getchannel("A").getbbox()
        if logo_bounds:
            img = img.crop(logo_bounds)
        img = img.resize(size, Image.Resampling.LANCZOS)

        mask = Image.new("L", size, 0)
        draw = ImageDraw.Draw(mask)
        draw.rounded_rectangle((0, 0, size[0], size[1]), radius=radius, fill=255)

        rounded = Image.new("RGBA", size, (0, 0, 0, 0))
        rounded.paste(img, (0, 0), mask=mask)
        return ctk.CTkImage(light_image=rounded, dark_image=rounded, size=size)
    except Exception:
        return None


def _create_eye_icon(visible: bool) -> ctk.CTkImage:
    size = (24, 24)
    icon = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon)
    eye_points = [
        (2, 12), (5, 8), (9, 5), (12, 4), (15, 5), (19, 8),
        (22, 12), (19, 16), (15, 19), (12, 20), (9, 19), (5, 16), (2, 12),
    ]
    draw.line(eye_points, fill="#64748B", width=2, joint="curve")
    draw.ellipse((9, 9, 15, 15), outline="#64748B", width=2)
    if not visible:
        draw.line((4, 4, 20, 20), fill="#64748B", width=2)
    return ctk.CTkImage(light_image=icon, dark_image=icon, size=(18, 18))


def _create_password_input(
    parent: tk.Misc,
    height: int,
    placeholder_text: str = "",
) -> Tuple[ctk.CTkEntry, ctk.CTkFrame]:
    field = ctk.CTkFrame(parent, fg_color="transparent")
    entry = ctk.CTkEntry(field, height=height, show="*", placeholder_text=placeholder_text)
    entry.pack(fill="both", expand=True)

    hidden_icon = _create_eye_icon(visible=False)
    visible_icon = _create_eye_icon(visible=True)

    def toggle_visibility() -> None:
        is_visible = entry.cget("show") == "*"
        entry.configure(show="" if is_visible else "*")
        toggle_button.configure(image=visible_icon if is_visible else hidden_icon)
        entry.focus_set()

    toggle_button = ctk.CTkButton(
        field,
        text="",
        image=hidden_icon,
        width=28,
        height=28,
        corner_radius=0,
        fg_color=("#F9F9FA", "#343638"),
        hover_color=("#F9F9FA", "#343638"),
        command=toggle_visibility,
    )
    toggle_button.place(relx=1, rely=0.5, anchor="e", x=-5)
    return entry, field


def parse_rupiah_amount(value: str) -> int:
    value = value.strip()
    if not value:
        return 0
    if value.isdigit():
        return int(value)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", value):
        return int(value.replace(".", ""))
    raise ValueError("Masukkan nominal rupiah bulat, contoh 15000 atau 15.000.")


def parse_discount_percent(value: str) -> float:
    value = value.strip()
    if not value:
        return 0.0
    if value.count(",") + value.count(".") > 1 or ("," in value and "." in value):
        raise ValueError("Format persentase tidak valid.")
    if not re.fullmatch(r"\d+(?:[,.]\d+)?", value):
        raise ValueError("Masukkan persentase berupa angka, contoh 10 atau 10,5.")
    try:
        percent = float(value.replace(",", "."))
    except ValueError as exc:
        raise ValueError("Masukkan persentase berupa angka, contoh 10 atau 10,5.") from exc
    if not isfinite(percent) or percent < 0:
        raise ValueError("Diskon harus angka valid dan tidak boleh negatif.")
    return percent


class ReceiptPreviewWindow(ctk.CTkToplevel):
    """Jendela preview struk thermal (58mm / 80mm) dan cetak PDF."""

    def __init__(
        self,
        parent: tk.Misc,
        receipt_data: Dict[str, Any],
        store_info: Dict[str, str],
        on_close_callback=None,
    ) -> None:
        super().__init__(parent)
        self.receipt_data = receipt_data
        self.store_info = store_info
        self.on_close_callback = on_close_callback

        self.title(f"Struk Pembayaran - {receipt_data['invoice_no']}")
        self.geometry("460x640")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.paper_size_var = ctk.StringVar(value="58")
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._handle_close)

    def _build_ui(self) -> None:
        header = ctk.CTkLabel(
            self,
            text="Transaksi Berhasil",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=BRAND_GREEN,
        )
        header.pack(pady=(15, 10))

        size_frame = ctk.CTkFrame(self, fg_color="transparent")
        size_frame.pack(pady=(0, 8))
        ctk.CTkLabel(size_frame, text="Ukuran Kertas Thermal:", font=ctk.CTkFont(size=12)).pack(
            side="left", padx=(0, 8)
        )
        ctk.CTkSegmentedButton(
            size_frame,
            values=["58", "80"],
            variable=self.paper_size_var,
            selected_color=BRAND_ORANGE,
            selected_hover_color=BRAND_ORANGE_HOVER,
            width=120,
            command=lambda _: self._refresh_receipt_preview(),
        ).pack(side="left")
        ctk.CTkLabel(size_frame, text="mm", font=ctk.CTkFont(size=12)).pack(side="left", padx=(4, 0))

        self.receipt_logo_img = load_rounded_logo(size=(56, 56), radius=12)
        if self.receipt_logo_img:
            ctk.CTkLabel(self, image=self.receipt_logo_img, text="").pack(pady=(0, 4))

        self.preview_box = ctk.CTkTextbox(
            self,
            width=400,
            height=380,
            font=ctk.CTkFont(family="Courier New", size=12),
            corner_radius=8,
        )
        self.preview_box.pack(padx=20, pady=8)
        self._refresh_receipt_preview()

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", padx=20, pady=(10, 15))

        ctk.CTkButton(
            btn_frame,
            text="Buka PDF untuk Cetak",
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            height=38,
            font=ctk.CTkFont(weight="bold"),
            command=lambda: self._export_pdf(auto_open=True),
        ).pack(fill="x", pady=(0, 6))

        row2 = ctk.CTkFrame(btn_frame, fg_color="transparent")
        row2.pack(fill="x")

        ctk.CTkButton(
            row2,
            text="Simpan PDF",
            fg_color="#475569",
            hover_color="#334155",
            height=34,
            command=lambda: self._export_pdf(auto_open=False),
        ).pack(side="left", expand=True, fill="x", padx=(0, 5))

        ctk.CTkButton(
            row2,
            text="Transaksi Baru",
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            height=34,
            font=ctk.CTkFont(weight="bold"),
            command=self._handle_close,
        ).pack(side="right", expand=True, fill="x", padx=(5, 0))

    def _format_receipt_text(self) -> str:
        w = 38 if self.paper_size_var.get() == "58" else 54
        lines = [
            self.store_info.get("store_name", "KIRA").upper().center(w),
        ]
        address = self.store_info.get("store_address", "").strip()
        phone = self.store_info.get("store_phone", "").strip()
        if address:
            lines.append(address[:w].center(w))
        if phone:
            lines.append(f"Telp: {phone}".center(w))
        lines.extend(
            [
                "-" * w,
                f"No Nota : {self.receipt_data['invoice_no']}",
                f"Waktu   : {self.receipt_data['transaction_date']}",
                f"Kasir   : {self.receipt_data['cashier_name']}",
                "-" * w,
            ]
        )
        for item in self.receipt_data["items"]:
            lines.append(item["product_name"][:w])
            left = f"  {item['qty']} x {format_rupiah(item['sell_price'])}"
            right = format_rupiah(item["subtotal"])
            space = max(1, w - len(left) - len(right))
            lines.append(f"{left}{' ' * space}{right}")

        lines.append("-" * w)

        def row_lr(lbl: str, val: str) -> str:
            sp = max(1, w - len(lbl) - len(val))
            return f"{lbl}{' ' * sp}{val}"

        lines.append(row_lr("Subtotal", format_rupiah(self.receipt_data["subtotal"])))
        if self.receipt_data.get("discount_amount", 0) > 0:
            lines.append(row_lr("Diskon", f"- {format_rupiah(self.receipt_data['discount_amount'])}"))
        lines.append(row_lr("TOTAL BAYAR", format_rupiah(self.receipt_data["total_amount"])))
        lines.append(
            row_lr(
                f"Bayar ({self.receipt_data['payment_method']})",
                format_rupiah(self.receipt_data["amount_paid"]),
            )
        )
        if self.receipt_data.get("change_amount", 0) > 0:
            lines.append(row_lr("Kembalian", format_rupiah(self.receipt_data["change_amount"])))
        lines.append("-" * w)
        lines.append(
            self.store_info.get("receipt_footer", "Terima kasih telah berbelanja!")[:w].center(w)
        )
        lines.append("Barang yang sudah dibeli tidak dapat ditukar".center(w))
        return "\n".join(lines)

    def _refresh_receipt_preview(self) -> None:
        paper_width = self.paper_size_var.get()
        font_size = 12 if paper_width == "58" else 10
        self.preview_box.configure(
            state="normal",
            font=ctk.CTkFont(family="Courier New", size=font_size),
        )
        self.preview_box.delete("1.0", "end")
        self.preview_box.insert("1.0", self._format_receipt_text())
        self.preview_box.configure(state="disabled")

    def _export_pdf(self, auto_open: bool = True) -> None:
        paper_mm = int(self.paper_size_var.get())
        try:
            pdf_path = generate_receipt_pdf(
                self.receipt_data,
                self.store_info,
                paper_width_mm=paper_mm,
            )
            if auto_open:
                open_pdf_file(pdf_path)
            else:
                messagebox.showinfo(
                    "PDF Tersimpan",
                    f"Struk berhasil disimpan ke:\n{os.path.abspath(pdf_path)}",
                    parent=self,
                )
        except Exception as exc:
            messagebox.showerror("Gagal Membuat PDF", f"Terjadi kesalahan: {exc}", parent=self)

    def _handle_close(self) -> None:
        self.grab_release()
        self.destroy()
        if self.on_close_callback:
            self.on_close_callback()


class PasswordChangeDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: tk.Misc,
        db: DatabaseManager,
        user: Dict[str, Any],
        on_saved_callback,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.user = user
        self.on_saved_callback = on_saved_callback

        self.title("Ganti Password")
        self.geometry("430x330")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        ctk.CTkLabel(
            self,
            text="Demi keamanan, buat password baru",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(pady=(22, 6))
        ctk.CTkLabel(
            self,
            text="Gunakan minimal 8 karakter.",
            text_color="#64748B",
        ).pack(pady=(0, 12))

        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=28)
        self.password_entry = self._add_password_field(form, "Password baru")
        self.confirm_entry = self._add_password_field(form, "Ulangi password baru")
        self.confirm_entry.bind("<Return>", lambda _: self._save())

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(fill="x", padx=28, pady=20)
        ctk.CTkButton(
            buttons,
            text="Batal",
            fg_color="#64748B",
            hover_color="#475569",
            command=self.destroy,
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(
            buttons,
            text="Simpan Password",
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            command=self._save,
        ).pack(side="right", expand=True, fill="x", padx=(6, 0))
        self.password_entry.focus()

    @staticmethod
    def _add_password_field(parent: ctk.CTkFrame, label: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, font=ctk.CTkFont(size=12, weight="bold")).pack(
            anchor="w", pady=(6, 2)
        )
        entry, field = _create_password_input(parent, height=36)
        field.pack(fill="x")
        return entry

    def _save(self) -> None:
        password = self.password_entry.get()
        confirmation = self.confirm_entry.get()
        if len(password.strip()) < 8:
            messagebox.showerror(
                "Password Tidak Valid",
                "Password harus memiliki minimal 8 karakter.",
                parent=self,
            )
            return
        if password != confirmation:
            messagebox.showerror(
                "Password Tidak Cocok",
                "Kedua password harus sama.",
                parent=self,
            )
            return

        try:
            self.db.update_password(self.user["id"], password)
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror("Gagal Mengubah Password", str(exc), parent=self)
            return

        messagebox.showinfo(
            "Password Diperbarui",
            "Password berhasil diperbarui.",
            parent=self,
        )
        self.grab_release()
        self.destroy()
        self.on_saved_callback()


class ProductFormDialog(ctk.CTkToplevel):
    """Form modal untuk tambah atau edit data produk."""

    def __init__(
        self,
        parent: tk.Misc,
        db: DatabaseManager,
        product: Optional[Dict[str, Any]] = None,
        on_saved_callback=None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.product = product
        self.on_saved_callback = on_saved_callback

        is_edit = product is not None
        self.title("Edit Produk" if is_edit else "Tambah Produk Baru")
        self.geometry("430x490")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._build_ui()

    def _build_ui(self) -> None:
        title_txt = "Edit Data Produk" if self.product else "Tambah Produk Baru"
        ctk.CTkLabel(self, text=title_txt, font=ctk.CTkFont(size=18, weight="bold")).pack(
            pady=(18, 12)
        )

        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=24)

        self.entry_sku = self._add_field(form, "Kode SKU / Barcode *")
        self.entry_name = self._add_field(form, "Nama Produk *")
        self.entry_category = self._add_field(form, "Kategori (contoh: Sembako, Minuman)")
        self.entry_cost = self._add_field(form, "Harga Modal / HPP (Rp) *")
        self.entry_sell = self._add_field(form, "Harga Jual (Rp) *")
        self.entry_stock = self._add_field(form, "Jumlah Stok *")

        if self.product:
            self.entry_sku.insert(0, str(self.product["sku"]))
            self.entry_name.insert(0, str(self.product["name"]))
            self.entry_category.insert(0, str(self.product["category"]))
            self.entry_cost.insert(0, str(int(self.product["cost_price"])))
            self.entry_sell.insert(0, str(int(self.product["sell_price"])))
            self.entry_stock.insert(0, str(int(self.product["stock"])))
        else:
            self.entry_category.insert(0, "Umum")
            self.entry_stock.insert(0, "0")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=24, pady=18)

        ctk.CTkButton(
            btn_row,
            text="Batal",
            fg_color="#64748B",
            hover_color="#475569",
            command=self.destroy,
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Simpan Produk",
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(weight="bold"),
            command=self._save,
        ).pack(side="right", expand=True, fill="x", padx=(6, 0))

    def _add_field(self, parent: ctk.CTkFrame, label_text: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label_text, font=ctk.CTkFont(size=12, weight="bold")).pack(
            anchor="w", pady=(6, 2)
        )
        entry = ctk.CTkEntry(parent, height=34)
        entry.pack(fill="x")
        return entry

    def _save(self) -> None:
        sku = self.entry_sku.get().strip()
        name = self.entry_name.get().strip()
        category = self.entry_category.get().strip() or "Umum"

        try:
            cost_price = parse_rupiah_amount(self.entry_cost.get())
            sell_price = parse_rupiah_amount(self.entry_sell.get())
            stock = int(self.entry_stock.get().strip() or 0)
        except ValueError:
            messagebox.showerror(
                "Input Tidak Valid",
                "Harga harus berupa nominal rupiah bulat (contoh 15.000) dan stok harus bilangan bulat.",
                parent=self,
            )
            return

        if self.product:
            ok, msg = self.db.update_product(
                self.product["id"], sku, name, category, cost_price, sell_price, stock
            )
        else:
            ok, msg = self.db.add_product(sku, name, category, cost_price, sell_price, stock)

        if ok:
            messagebox.showinfo("Berhasil", msg, parent=self)
            self.destroy()
            if self.on_saved_callback:
                self.on_saved_callback()
        else:
            messagebox.showerror("Gagal Menyimpan", msg, parent=self)


class BarcodePreviewDialog(ctk.CTkToplevel):
    """Menampilkan gambar barcode produk hasil generate dan tombol buka file."""

    def __init__(self, parent: tk.Misc, product: Dict[str, Any], image_path: str) -> None:
        super().__init__(parent)
        self.image_path = image_path
        self.title(f"Barcode Produk - {product['sku']}")
        self.geometry("420x340")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text=product["name"],
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(pady=(16, 4))

        ctk.CTkLabel(
            self,
            text=f"SKU: {product['sku']}  |  Harga: {format_rupiah(product['sell_price'])}",
            font=ctk.CTkFont(size=12),
        ).pack(pady=(0, 12))

        pil_img = Image.open(image_path)
        w, h = pil_img.size
        scale = min(340 / max(w, 1), 150 / max(h, 1), 1.0)
        disp_size = (int(w * scale), int(h * scale))

        ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=disp_size)
        img_label = ctk.CTkLabel(self, image=ctk_img, text="")
        img_label.pack(pady=8)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", padx=24)

        ctk.CTkButton(
            btn_frame,
            text="Buka Gambar untuk Cetak",
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=lambda: open_pdf_file(self.image_path),
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            btn_frame,
            text="Tutup",
            fg_color="#64748B",
            hover_color="#475569",
            command=self.destroy,
        ).pack(side="right", expand=True, fill="x", padx=(6, 0))


class PosUmkmApp(ctk.CTk):
    """Aplikasi Utama POS / Kasir UMKM."""

    def __init__(self) -> None:
        super().__init__()
        self.db = DatabaseManager(DEFAULT_DB_PATH)
        self.current_user: Optional[Dict[str, Any]] = None
        self.cart: List[Dict[str, Any]] = []
        self.active_page_name: str = ""
        self._window_icon_ref: Optional[ImageTk.PhotoImage] = None

        self.title("KIRA POS - Kasir Toko Ritel")
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        window_width = max(760, min(1260, screen_width - 40))
        window_height = max(520, min(760, screen_height - 80))
        self.geometry(f"{window_width}x{window_height}")
        self.minsize(min(1100, window_width), min(680, window_height))
        self._apply_window_icon()

        self.container = ctk.CTkFrame(self, corner_radius=0)
        self.container.pack(fill="both", expand=True)

        self.show_login_screen()

    def _apply_window_icon(self) -> None:
        """Memasang assets/logo.png sebagai ikon jendela dan taskbar OS."""
        logo_path = find_logo_path()
        if not logo_path:
            return
        try:
            pil_img = Image.open(logo_path).convert("RGBA")
            icon_64 = pil_img.resize((64, 64), Image.Resampling.LANCZOS)
            self._window_icon_ref = ImageTk.PhotoImage(icon_64)
            self.iconphoto(True, self._window_icon_ref)

            if platform.system() == "Windows":
                assets_dir = os.path.join(BASE_DIR, "assets")
                os.makedirs(assets_dir, exist_ok=True)
                ico_path = os.path.join(assets_dir, "logo.ico")
                if not os.path.exists(ico_path):
                    pil_img.save(
                        ico_path,
                        format="ICO",
                        sizes=[(16, 16), (32, 32), (48, 48), (64, 64)],
                    )
                self.iconbitmap(ico_path)
        except Exception:
            pass

    def _clear_container(self) -> None:
        for widget in self.container.winfo_children():
            widget.destroy()

    # ==================== LAYAR LOGIN ====================

    def show_login_screen(self) -> None:
        self._clear_container()
        self.current_user = None
        self.cart.clear()

        wrapper = ctk.CTkFrame(self.container, fg_color="transparent")
        wrapper.place(relx=0.5, rely=0.5, anchor="center")

        card = ctk.CTkFrame(wrapper, width=410, height=520, corner_radius=16)
        card.pack(padx=20, pady=20)
        card.pack_propagate(False)

        # Logo Aplikasi (assets/logo.png)
        self.login_logo_img = load_rounded_logo(size=(88, 88), radius=20)
        if self.login_logo_img:
            ctk.CTkLabel(card, image=self.login_logo_img, text="").pack(pady=(26, 8))
        else:
            ctk.CTkLabel(
                card,
                text="K",
                font=ctk.CTkFont(size=34, weight="bold"),
                text_color=BRAND_ORANGE,
            ).pack(pady=(28, 8))

        ctk.CTkLabel(
            card,
            text="KIRA POS",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=BRAND_GREEN,
        ).pack(pady=(0, 2))

        ctk.CTkLabel(
            card,
            text="Sistem Kasir Toko Ritel",
            font=ctk.CTkFont(size=12),
            text_color="#64748B",
        ).pack(pady=(0, 18))

        ctk.CTkLabel(card, text="Username", font=ctk.CTkFont(size=12, weight="bold")).pack(
            anchor="w", padx=36
        )
        self.login_user_entry = ctk.CTkEntry(
            card, placeholder_text="Masukkan username", height=38
        )
        self.login_user_entry.pack(fill="x", padx=36, pady=(4, 12))

        ctk.CTkLabel(card, text="Password", font=ctk.CTkFont(size=12, weight="bold")).pack(
            anchor="w", padx=36
        )
        self.login_pass_entry, password_field = _create_password_input(
            card, height=38, placeholder_text="Masukkan password"
        )
        password_field.pack(fill="x", padx=36, pady=(4, 20))

        self.login_user_entry.bind("<Return>", lambda _: self.login_pass_entry.focus())
        self.login_pass_entry.bind("<Return>", lambda _: self._handle_login())

        ctk.CTkButton(
            card,
            text="MASUK KE APLIKASI",
            height=40,
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._handle_login,
        ).pack(fill="x", padx=36)

        ctk.CTkLabel(
            card,
            text=f"© {datetime.now().year} KIRA POS",
            font=ctk.CTkFont(size=11),
            text_color="#64748B",
        ).pack(pady=(16, 10))

        self.login_user_entry.focus()

    def _handle_login(self) -> None:
        username = self.login_user_entry.get()
        password = self.login_pass_entry.get()
        user = self.db.authenticate_user(username, password)
        if not user:
            messagebox.showerror("Login Gagal", "Username atau password salah!")
            return

        if user["must_change_password"]:
            PasswordChangeDialog(
                self,
                self.db,
                user,
                on_saved_callback=lambda: self._complete_login(user),
            )
            return

        self._complete_login(user)

    def _complete_login(self, user: Dict[str, Any]) -> None:
        self.current_user = user
        self._build_main_shell()

    # ==================== KERANGKA UTAMA (SIDEBAR + CONTENT) ====================

    def _build_main_shell(self) -> None:
        self._clear_container()
        assert self.current_user is not None

        self.container.grid_columnconfigure(1, weight=1)
        self.container.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(self.container, width=225, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        # Logo Aplikasi di Header Sidebar
        self.sidebar_logo_img = load_rounded_logo(size=(68, 68), radius=16)
        if self.sidebar_logo_img:
            ctk.CTkLabel(sidebar, image=self.sidebar_logo_img, text="").pack(pady=(20, 8))

        store_info = self.db.get_store_settings()
        ctk.CTkLabel(
            sidebar,
            text=store_info.get("store_name", "KIRA"),
            font=ctk.CTkFont(size=15, weight="bold"),
            wraplength=195,
        ).pack(pady=(4, 4), padx=12)

        role_badge_color = BRAND_ORANGE if self.current_user["role"] == "admin" else BRAND_GREEN
        ctk.CTkLabel(
            sidebar,
            text=self.current_user["role"].upper(),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=role_badge_color,
        ).pack(pady=(0, 18), padx=12)

        self.nav_buttons: Dict[str, ctk.CTkButton] = {}

        if self.current_user["role"] == "admin":
            self._add_nav_button(
                sidebar, "dashboard", "Dashboard", self.show_dashboard_page
            )
            self._add_nav_button(
                sidebar, "transactions", "Transaksi", self.show_pos_page
            )
            self._add_nav_button(
                sidebar, "products", "Produk", self.show_products_page
            )
            self._add_nav_button(
                sidebar, "settings", "Pengaturan Toko", self.show_settings_page
            )
        else:
            self._add_nav_button(
                sidebar, "transactions", "Transaksi", self.show_pos_page
            )

        bottom_box = ctk.CTkFrame(sidebar, fg_color="transparent")
        bottom_box.pack(side="bottom", fill="x", padx=14, pady=18)

        ctk.CTkButton(
            bottom_box,
            text="Keluar",
            fg_color="#DC2626",
            hover_color="#B91C1C",
            height=34,
            command=self.show_login_screen,
        ).pack(fill="x")

        self.main_area = ctk.CTkFrame(self.container, corner_radius=0, fg_color="transparent")
        self.main_area.grid(row=0, column=1, sticky="nsew", padx=14, pady=14)

        self.show_pos_page()

    def _add_nav_button(self, parent: ctk.CTkFrame, key: str, label: str, command) -> None:
        btn = ctk.CTkButton(
            parent,
            text=label,
            anchor="w",
            height=40,
            corner_radius=8,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="transparent",
            text_color=("gray15", "gray90"),
            hover_color=("gray85", "gray25"),
            command=command,
        )
        btn.pack(fill="x", padx=12, pady=4)
        self.nav_buttons[key] = btn

    def _set_active_nav(self, active_key: str) -> None:
        self.active_page_name = active_key
        for key, btn in self.nav_buttons.items():
            if key == active_key:
                btn.configure(fg_color=BRAND_ORANGE, text_color="white")
            else:
                btn.configure(fg_color="transparent", text_color=("gray15", "gray90"))

    def _clear_main_area(self) -> None:
        for widget in self.main_area.winfo_children():
            widget.destroy()

    # ==================== HALAMAN 1: KASIR (POS) ====================

    def show_pos_page(self) -> None:
        self._set_active_nav("transactions")
        self._clear_main_area()

        self.main_area.grid_columnconfigure(0, weight=3)
        self.main_area.grid_columnconfigure(1, weight=2)
        self.main_area.grid_rowconfigure(0, weight=1)
        self.main_area.grid_rowconfigure(1, weight=0)

        # --- PANEL KIRI: SCAN BARCODE & KATALOG PRODUK ---
        left_panel = ctk.CTkFrame(self.main_area, corner_radius=12)
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left_panel.grid_rowconfigure(2, weight=1)
        left_panel.grid_columnconfigure(0, weight=1)

        scan_box = ctk.CTkFrame(left_panel, fg_color=("gray92", "gray20"), corner_radius=10)
        scan_box.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        scan_box.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            scan_box,
            text="Pindai Barcode / SKU:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=(12, 8), pady=10)

        self.pos_barcode_entry = ctk.CTkEntry(
            scan_box,
            placeholder_text="Arahkan kursor ke sini, pindai barcode atau ketik SKU lalu tekan Enter...",
            height=36,
        )
        self.pos_barcode_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=10)
        self.pos_barcode_entry.bind("<Return>", self._on_barcode_scanned)

        ctk.CTkButton(
            scan_box,
            text="Tambah",
            width=80,
            height=36,
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=lambda: self._on_barcode_scanned(None),
        ).grid(row=0, column=2, padx=(0, 12), pady=10)

        filter_row = ctk.CTkFrame(left_panel, fg_color="transparent")
        filter_row.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        filter_row.grid_columnconfigure(0, weight=1)

        self.pos_search_var = ctk.StringVar()
        self.pos_search_var.trace_add("write", lambda *_: self._refresh_pos_catalog())
        search_entry = ctk.CTkEntry(
            filter_row,
            textvariable=self.pos_search_var,
            placeholder_text="Cari nama produk...",
            height=34,
        )
        search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        categories = ["Semua"] + self.db.get_categories()
        self.pos_category_var = ctk.StringVar(value="Semua")
        cat_menu = ctk.CTkOptionMenu(
            filter_row,
            values=categories,
            variable=self.pos_category_var,
            fg_color=BRAND_GREEN,
            button_color=BRAND_GREEN_HOVER,
            button_hover_color=BRAND_GREEN_HOVER,
            width=150,
            height=34,
            command=lambda _: self._refresh_pos_catalog(),
        )
        cat_menu.grid(row=0, column=1)

        self.pos_catalog_scroll = ctk.CTkScrollableFrame(left_panel, corner_radius=8)
        self.pos_catalog_scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.pos_catalog_scroll.grid_columnconfigure((0, 1), weight=1)

        # --- PANEL KANAN: KERANJANG & PEMBAYARAN ---
        right_panel = ctk.CTkFrame(self.main_area, corner_radius=12)
        right_panel.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right_panel.grid_rowconfigure(1, weight=1)
        right_panel.grid_columnconfigure(0, weight=1)

        cart_header = ctk.CTkFrame(right_panel, fg_color="transparent")
        cart_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        ctk.CTkLabel(
            cart_header,
            text="Keranjang Belanja",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(side="left")

        ctk.CTkButton(
            cart_header,
            text="Kosongkan",
            width=85,
            height=28,
            fg_color="#EF4444",
            hover_color="#DC2626",
            command=self._clear_cart,
        ).pack(side="right")

        self.cart_scroll = ctk.CTkScrollableFrame(right_panel, corner_radius=8)
        self.cart_scroll.grid(row=1, column=0, sticky="nsew", padx=14, pady=4)
        self.cart_scroll.grid_columnconfigure(0, weight=1)

        checkout_box = ctk.CTkFrame(right_panel, fg_color=("gray92", "gray20"), corner_radius=10)
        checkout_box.grid(row=2, column=0, sticky="ew", padx=14, pady=(6, 14))
        checkout_box.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(checkout_box, text="Diskon:", font=ctk.CTkFont(size=12, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4)
        )
        disc_frame = ctk.CTkFrame(checkout_box, fg_color="transparent")
        disc_frame.grid(row=0, column=1, sticky="ew", padx=12, pady=(10, 4))

        self.discount_type_var = ctk.StringVar(value="Nominal")
        ctk.CTkSegmentedButton(
            disc_frame,
            values=["Nominal", "Persen"],
            variable=self.discount_type_var,
            selected_color=BRAND_ORANGE,
            selected_hover_color=BRAND_ORANGE_HOVER,
            width=125,
            command=lambda _: self._recalculate_totals(),
        ).pack(side="left", padx=(0, 6))

        self.discount_val_var = ctk.StringVar(value="0")
        self.discount_val_var.trace_add("write", lambda *_: self._recalculate_totals())
        ctk.CTkEntry(
            disc_frame,
            textvariable=self.discount_val_var,
            height=30,
            placeholder_text="0",
        ).pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(
            checkout_box, text="Pembayaran:", font=ctk.CTkFont(size=12, weight="bold")
        ).grid(row=1, column=0, sticky="w", padx=12, pady=4)
        self.payment_method_var = ctk.StringVar(value="Tunai")
        self.payment_received_var = ctk.BooleanVar(value=False)
        ctk.CTkSegmentedButton(
            checkout_box,
            values=["Tunai", "QRIS", "Transfer"],
            variable=self.payment_method_var,
            selected_color=BRAND_ORANGE,
            selected_hover_color=BRAND_ORANGE_HOVER,
            command=self._on_payment_method_change,
        ).grid(row=1, column=1, sticky="ew", padx=12, pady=4)

        self.lbl_subtotal = ctk.CTkLabel(
            checkout_box, text="Subtotal: Rp 0", font=ctk.CTkFont(size=12)
        )
        self.lbl_subtotal.grid(row=2, column=0, columnspan=2, sticky="e", padx=12, pady=(6, 0))

        self.lbl_total_bayar = ctk.CTkLabel(
            checkout_box,
            text="TOTAL: Rp 0",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=BRAND_ORANGE,
        )
        self.lbl_total_bayar.grid(row=3, column=0, columnspan=2, sticky="e", padx=12, pady=(2, 6))

        self.amount_paid_label = ctk.CTkLabel(
            checkout_box, text="Uang Diterima (Rp):", font=ctk.CTkFont(size=12, weight="bold")
        )
        self.amount_paid_label.grid(row=4, column=0, sticky="w", padx=12, pady=4)

        self.amount_paid_var = ctk.StringVar(value="0")
        self.amount_paid_var.trace_add("write", lambda *_: self._recalculate_totals())
        self.entry_amount_paid = ctk.CTkEntry(
            checkout_box,
            textvariable=self.amount_paid_var,
            height=36,
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.entry_amount_paid.grid(row=4, column=1, sticky="ew", padx=12, pady=4)
        self.entry_amount_paid.bind("<Return>", lambda _: self._process_checkout())

        self.quick_payment_row = ctk.CTkFrame(checkout_box, fg_color="transparent")
        self.quick_payment_row.grid(row=5, column=0, columnspan=2, sticky="ew", padx=12, pady=4)

        ctk.CTkButton(
            self.quick_payment_row,
            text="Uang Pas",
            height=32,
            fg_color="#475569",
            command=self._set_exact_cash,
        ).pack(side="left", expand=True, fill="x", padx=2)
        for nominal in [20000, 50000, 100000]:
            ctk.CTkButton(
                self.quick_payment_row,
                text=f"{nominal // 1000}rb",
                height=32,
                fg_color="#64748B",
                command=lambda n=nominal: self.amount_paid_var.set(str(n)),
            ).pack(side="left", expand=True, fill="x", padx=2)

        self.payment_received_checkbox = ctk.CTkCheckBox(
            checkout_box,
            text="Pembayaran sudah diterima",
            variable=self.payment_received_var,
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
        )
        self.payment_received_checkbox.grid(
            row=6, column=0, columnspan=2, sticky="w", padx=12, pady=(4, 0)
        )
        self.payment_received_checkbox.grid_remove()

        self.lbl_change = ctk.CTkLabel(
            checkout_box,
            text="Kembalian: Rp 0",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=BRAND_GREEN,
        )
        self.lbl_change.grid(row=7, column=0, columnspan=2, sticky="e", padx=12, pady=(4, 8))

        ctk.CTkButton(
            checkout_box,
            text="SELESAIKAN TRANSAKSI",
            height=44,
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._process_checkout,
        ).grid(row=8, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))

        self._refresh_pos_catalog()
        self._refresh_cart_ui()
        self.after(150, self.pos_barcode_entry.focus)

    def _on_barcode_scanned(self, _event=None) -> None:
        code = self.pos_barcode_entry.get().strip()
        if not code:
            return

        product = self.db.get_product_by_sku(code)
        if product:
            self._add_to_cart(product)
            self.pos_barcode_entry.delete(0, "end")
            self.pos_barcode_entry.focus()
        else:
            matches = self.db.get_all_products(search_query=code)
            if len(matches) == 1:
                self._add_to_cart(matches[0])
                self.pos_barcode_entry.delete(0, "end")
            else:
                messagebox.showwarning(
                    "Produk Tidak Ditemukan",
                    f"Kode barcode / SKU '{code}' tidak terdaftar di database.",
                )
                self.pos_barcode_entry.select_range(0, "end")
                self.pos_barcode_entry.focus()

    def _refresh_pos_catalog(self) -> None:
        for widget in self.pos_catalog_scroll.winfo_children():
            widget.destroy()

        products = self.db.get_all_products(
            search_query=self.pos_search_var.get(),
            category=self.pos_category_var.get(),
        )

        if not products:
            ctk.CTkLabel(
                self.pos_catalog_scroll,
                text="Tidak ada produk yang cocok.",
                text_color="#64748B",
            ).grid(row=0, column=0, columnspan=2, pady=30)
            return

        for idx, prod in enumerate(products):
            r = idx // 2
            c = idx % 2
            stock = int(prod["stock"])

            card = ctk.CTkFrame(
                self.pos_catalog_scroll,
                corner_radius=10,
                border_width=1,
                border_color=("#CBD5E1", "#334155"),
            )
            card.grid(row=r, column=c, sticky="nsew", padx=5, pady=5)

            ctk.CTkLabel(
                card,
                text=prod["name"],
                font=ctk.CTkFont(size=13, weight="bold"),
                anchor="w",
                wraplength=210,
            ).pack(fill="x", padx=10, pady=(8, 2))

            ctk.CTkLabel(
                card,
                text=f"SKU: {prod['sku']} • {prod['category']}",
                font=ctk.CTkFont(size=11),
                text_color="#64748B",
                anchor="w",
            ).pack(fill="x", padx=10)

            bottom = ctk.CTkFrame(card, fg_color="transparent")
            bottom.pack(fill="x", padx=10, pady=(6, 8))

            ctk.CTkLabel(
                bottom,
                text=format_rupiah(prod["sell_price"]),
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=BRAND_ORANGE,
            ).pack(side="left")

            stock_color = "#DC2626" if stock <= 0 else ("#D97706" if stock < 5 else BRAND_GREEN)
            ctk.CTkLabel(
                bottom,
                text=f"Stok: {stock}",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=stock_color,
            ).pack(side="right", padx=(0, 8))

            btn_state = "normal" if stock > 0 else "disabled"
            ctk.CTkButton(
                card,
                text="+ Tambah" if stock > 0 else "Stok Habis",
                height=28,
                fg_color=BRAND_GREEN,
                hover_color=BRAND_GREEN_HOVER,
                state=btn_state,
                command=lambda p=prod: self._add_to_cart(p),
            ).pack(fill="x", padx=10, pady=(0, 8))

    def _add_to_cart(self, product: Dict[str, Any]) -> None:
        max_stock = int(product["stock"])
        if max_stock <= 0:
            messagebox.showwarning("Stok Habis", f"Stok '{product['name']}' sedang kosong.")
            return

        for item in self.cart:
            if item["product_id"] == product["id"]:
                if item["qty"] + 1 > max_stock:
                    messagebox.showwarning(
                        "Batas Stok",
                        f"Stok '{product['name']}' hanya tersedia {max_stock} unit.",
                    )
                    return
                item["qty"] += 1
                self._refresh_cart_ui()
                return

        self.cart.append(
            {
                "product_id": product["id"],
                "sku": product["sku"],
                "name": product["name"],
                "sell_price": float(product["sell_price"]),
                "stock": max_stock,
                "qty": 1,
            }
        )
        self._refresh_cart_ui()

    def _update_cart_qty(self, product_id: int, delta: int) -> None:
        for idx, item in enumerate(self.cart):
            if item["product_id"] == product_id:
                new_qty = item["qty"] + delta
                if new_qty <= 0:
                    self.cart.pop(idx)
                elif new_qty > item["stock"]:
                    messagebox.showwarning(
                        "Batas Stok",
                        f"Stok maksimal untuk '{item['name']}' adalah {item['stock']}.",
                    )
                    return
                else:
                    item["qty"] = new_qty
                break
        self._refresh_cart_ui()

    def _clear_cart(self) -> None:
        self.cart.clear()
        self.discount_val_var.set("0")
        self.amount_paid_var.set("0")
        self.payment_received_var.set(False)
        self._refresh_cart_ui()
        self.pos_barcode_entry.focus()

    def _refresh_cart_ui(self) -> None:
        for widget in self.cart_scroll.winfo_children():
            widget.destroy()

        if not self.cart:
            ctk.CTkLabel(
                self.cart_scroll,
                text="Keranjang masih kosong.\nScan barcode atau pilih produk di sebelah kiri.",
                text_color="#64748B",
            ).pack(pady=40)
        else:
            for item in self.cart:
                row = ctk.CTkFrame(self.cart_scroll, corner_radius=8)
                row.pack(fill="x", pady=4, padx=2)

                info_col = ctk.CTkFrame(row, fg_color="transparent")
                info_col.pack(side="left", fill="both", expand=True, padx=8, pady=6)

                ctk.CTkLabel(
                    info_col,
                    text=item["name"],
                    font=ctk.CTkFont(size=12, weight="bold"),
                    anchor="w",
                ).pack(fill="x")

                line_total = item["sell_price"] * item["qty"]
                ctk.CTkLabel(
                    info_col,
                    text=f"{format_rupiah(item['sell_price'])} x {item['qty']} = {format_rupiah(line_total)}",
                    font=ctk.CTkFont(size=11),
                    text_color=BRAND_ORANGE,
                    anchor="w",
                ).pack(fill="x")

                ctrl_col = ctk.CTkFrame(row, fg_color="transparent")
                ctrl_col.pack(side="right", padx=8, pady=6)

                ctk.CTkButton(
                    ctrl_col,
                    text="-",
                    width=32,
                    height=32,
                    fg_color="#64748B",
                    command=lambda pid=item["product_id"]: self._update_cart_qty(pid, -1),
                ).pack(side="left", padx=2)

                ctk.CTkLabel(
                    ctrl_col,
                    text=str(item["qty"]),
                    width=28,
                    font=ctk.CTkFont(size=12, weight="bold"),
                ).pack(side="left", padx=2)

                ctk.CTkButton(
                    ctrl_col,
                    text="+",
                    width=32,
                    height=32,
                    fg_color=BRAND_GREEN,
                    hover_color=BRAND_GREEN_HOVER,
                    command=lambda pid=item["product_id"]: self._update_cart_qty(pid, 1),
                ).pack(side="left", padx=2)

                ctk.CTkButton(
                    ctrl_col,
                    text="X",
                    width=32,
                    height=32,
                    fg_color="#DC2626",
                    hover_color="#B91C1C",
                    command=lambda pid=item["product_id"], qty=item["qty"]: self._update_cart_qty(
                        pid, -qty
                    ),
                ).pack(side="left", padx=(6, 0))

        self._recalculate_totals()

    def _compute_current_totals(self) -> Dict[str, Any]:
        subtotal = sum(item["sell_price"] * item["qty"] for item in self.cart)
        disc_type = "percent" if self.discount_type_var.get() == "Persen" else "nominal"
        input_error = None
        try:
            if disc_type == "percent":
                disc_raw = parse_discount_percent(self.discount_val_var.get())
            else:
                disc_raw = parse_rupiah_amount(self.discount_val_var.get())
        except ValueError as exc:
            disc_raw = 0.0
            input_error = f"Diskon: {exc}"

        if disc_type == "percent":
            disc_raw = max(0.0, min(100.0, disc_raw))
        disc_amount = calculate_discount_amount(subtotal, disc_type, disc_raw)

        total_bayar = max(0.0, subtotal - disc_amount)

        if self.payment_method_var.get() == "Tunai":
            try:
                paid = parse_rupiah_amount(self.amount_paid_var.get())
            except ValueError as exc:
                paid = 0.0
                input_error = input_error or f"Uang diterima: {exc}"
        else:
            paid = total_bayar

        change = paid - total_bayar
        return {
            "subtotal": subtotal,
            "discount_type": disc_type,
            "discount_value": disc_raw,
            "discount_amount": disc_amount,
            "total_bayar": total_bayar,
            "amount_paid": paid,
            "change": change,
            "input_error": input_error,
        }

    def _recalculate_totals(self) -> None:
        if not hasattr(self, "lbl_subtotal"):
            return
        totals = self._compute_current_totals()
        self.lbl_subtotal.configure(text=f"Subtotal: {format_rupiah(totals['subtotal'])}")
        self.lbl_total_bayar.configure(text=f"TOTAL: {format_rupiah(totals['total_bayar'])}")

        if totals["input_error"]:
            self.lbl_change.configure(
                text="Periksa format nominal",
                text_color="#DC2626",
            )
            return

        if totals["change"] >= 0:
            self.lbl_change.configure(
                text=f"Kembalian: {format_rupiah(totals['change'])}",
                text_color=BRAND_GREEN,
            )
        else:
            self.lbl_change.configure(
                text=f"Kurang: {format_rupiah(abs(totals['change']))}",
                text_color="#DC2626",
            )

    def _set_exact_cash(self) -> None:
        totals = self._compute_current_totals()
        self.amount_paid_var.set(str(int(round(totals["total_bayar"]))))

    def _on_payment_method_change(self, method: str) -> None:
        if method == "Tunai":
            self._set_exact_cash()
            self.amount_paid_label.grid()
            self.entry_amount_paid.grid()
            self.quick_payment_row.grid()
            self.lbl_change.grid()
            self.payment_received_checkbox.grid_remove()
        else:
            self._set_exact_cash()
            self.amount_paid_label.grid_remove()
            self.entry_amount_paid.grid_remove()
            self.quick_payment_row.grid_remove()
            self.lbl_change.grid_remove()
            self.payment_received_checkbox.configure(text="Pembayaran sudah diterima")
            self.payment_received_checkbox.grid()
        self.payment_received_var.set(False)

    def _process_checkout(self) -> None:
        assert self.current_user is not None
        if not self.cart:
            messagebox.showwarning("Keranjang Kosong", "Tambahkan produk terlebih dahulu.")
            return

        totals = self._compute_current_totals()
        if totals["input_error"]:
            messagebox.showerror("Nominal Tidak Valid", totals["input_error"])
            return

        if (
            self.payment_method_var.get() in ("QRIS", "Transfer")
            and not self.payment_received_var.get()
        ):
            messagebox.showwarning(
                "Konfirmasi Pembayaran",
                "Pastikan pembayaran QRIS/transfer sudah diterima sebelum melanjutkan.",
            )
            return

        if totals["amount_paid"] < totals["total_bayar"]:
            messagebox.showerror(
                "Pembayaran Kurang",
                f"Nominal uang diterima ({format_rupiah(totals['amount_paid'])}) kurang dari "
                f"Total Bayar ({format_rupiah(totals['total_bayar'])}).",
            )
            self.entry_amount_paid.focus()
            return

        ok, result = self.db.create_transaction(
            cashier_name=self.current_user["full_name"],
            cart_items=self.cart,
            discount_type=str(totals["discount_type"]),
            discount_value=totals["discount_value"],
            payment_method=self.payment_method_var.get(),
            amount_paid=totals["amount_paid"],
        )

        if not ok:
            messagebox.showerror("Transaksi Gagal", str(result))
            return

        store_info = self.db.get_store_settings()
        self._clear_cart()
        self._refresh_pos_catalog()

        ReceiptPreviewWindow(
            self,
            receipt_data=result,
            store_info=store_info,
            on_close_callback=lambda: self.pos_barcode_entry.focus(),
        )

    # ==================== HALAMAN 2: MANAJEMEN PRODUK & BARCODE ====================

    def show_products_page(self) -> None:
        self._set_active_nav("products")
        self._clear_main_area()

        self.main_area.grid_columnconfigure(0, weight=1)
        self.main_area.grid_columnconfigure(1, weight=0)
        self.main_area.grid_rowconfigure(0, weight=0)
        self.main_area.grid_rowconfigure(1, weight=1)

        top_bar = ctk.CTkFrame(self.main_area, corner_radius=12)
        top_bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))

        ctk.CTkLabel(
            top_bar,
            text="Manajemen Produk, Stok & Barcode",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).pack(side="left", padx=16, pady=12)

        btn_group = ctk.CTkFrame(top_bar, fg_color="transparent")
        btn_group.pack(side="right", padx=14, pady=10)

        ctk.CTkButton(
            btn_group,
            text="Template Excel",
            width=120,
            fg_color="#475569",
            hover_color="#334155",
            command=self._download_excel_template,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            btn_group,
            text="Impor Excel",
            width=115,
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=self._import_products_excel,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            btn_group,
            text="+ Tambah Produk",
            width=140,
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(weight="bold"),
            command=self._open_add_product,
        ).pack(side="left", padx=(4, 0))

        table_card = ctk.CTkFrame(self.main_area, corner_radius=12)
        table_card.grid(row=1, column=0, sticky="nsew")
        table_card.grid_columnconfigure(0, weight=1)
        table_card.grid_rowconfigure(1, weight=1)

        filter_bar = ctk.CTkFrame(table_card, fg_color="transparent")
        filter_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=12)

        self.prod_search_var = ctk.StringVar()
        self.prod_search_var.trace_add("write", lambda *_: self._refresh_products_table())
        ctk.CTkEntry(
            filter_bar,
            textvariable=self.prod_search_var,
            placeholder_text="Cari SKU atau Nama Produk...",
            width=280,
            height=34,
        ).pack(side="left", padx=(0, 10))

        self.low_stock_only_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            filter_bar,
            text="Stok di Bawah 5",
            variable=self.low_stock_only_var,
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=self._refresh_products_table,
        ).pack(side="left", padx=8)

        tree_frame = ctk.CTkFrame(table_card, fg_color="transparent")
        tree_frame.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))
        tree_frame.grid_columnconfigure(0, weight=1)
        tree_frame.grid_rowconfigure(0, weight=1)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=30, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))

        columns = ("id", "sku", "name", "category", "cost", "sell", "stock", "status")
        self.products_tree = ttk.Treeview(
            tree_frame, columns=columns, show="headings", selectmode="browse"
        )
        headers = {
            "id": ("ID", 50),
            "sku": ("Kode SKU", 130),
            "name": ("Nama Produk", 260),
            "category": ("Kategori", 120),
            "cost": ("Harga Modal", 120),
            "sell": ("Harga Jual", 120),
            "stock": ("Stok", 75),
            "status": ("Status Stok", 130),
        }
        for col_id, (heading_text, width) in headers.items():
            self.products_tree.heading(col_id, text=heading_text)
            anchor = "center" if col_id in ("id", "stock", "status") else "w"
            self.products_tree.column(col_id, width=width, anchor=anchor)

        self.products_tree.tag_configure("out_of_stock", background="#FEE2E2", foreground="#991B1B")
        self.products_tree.tag_configure("low_stock", background="#FEF3C7", foreground="#92400E")

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.products_tree.yview)
        horizontal_scrollbar = ttk.Scrollbar(
            tree_frame, orient="horizontal", command=self.products_tree.xview
        )
        self.products_tree.configure(
            yscrollcommand=scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        self.products_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")

        action_bar = ctk.CTkFrame(table_card, fg_color="transparent")
        action_bar.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 14))

        ctk.CTkButton(
            action_bar,
            text="Buat Barcode",
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=self._generate_selected_barcode,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            action_bar,
            text="Edit Produk",
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            command=self._open_edit_product,
        ).pack(side="left", padx=8)

        ctk.CTkButton(
            action_bar,
            text="Hapus Produk",
            fg_color="#DC2626",
            hover_color="#B91C1C",
            command=self._delete_selected_product,
        ).pack(side="left", padx=8)

        self._refresh_products_table()

    def _refresh_products_table(self) -> None:
        for row in self.products_tree.get_children():
            self.products_tree.delete(row)

        products = self.db.get_all_products(search_query=self.prod_search_var.get())
        if self.low_stock_only_var.get():
            products = [p for p in products if int(p["stock"]) < 5]

        for p in products:
            stock = int(p["stock"])
            if stock <= 0:
                status_text = "STOK HABIS"
                tag = ("out_of_stock",)
            elif stock < 5:
                status_text = "STOK MENIPIS"
                tag = ("low_stock",)
            else:
                status_text = "Aman"
                tag = ()

            self.products_tree.insert(
                "",
                "end",
                values=(
                    p["id"],
                    p["sku"],
                    p["name"],
                    p["category"],
                    format_rupiah(p["cost_price"]),
                    format_rupiah(p["sell_price"]),
                    stock,
                    status_text,
                ),
                tags=tag,
            )

    def _get_selected_product_id(self) -> Optional[int]:
        selected = self.products_tree.selection()
        if not selected:
            messagebox.showwarning("Pilih Produk", "Silakan pilih baris produk pada tabel terlebih dahulu.")
            return None
        values = self.products_tree.item(selected[0], "values")
        return int(values[0])

    def _open_add_product(self) -> None:
        ProductFormDialog(self, self.db, product=None, on_saved_callback=self._refresh_products_table)

    def _open_edit_product(self) -> None:
        prod_id = self._get_selected_product_id()
        if prod_id is None:
            return
        product = self.db.get_product_by_id(prod_id)
        if product:
            ProductFormDialog(
                self, self.db, product=product, on_saved_callback=self._refresh_products_table
            )

    def _delete_selected_product(self) -> None:
        prod_id = self._get_selected_product_id()
        if prod_id is None:
            return
        product = self.db.get_product_by_id(prod_id)
        if not product:
            return

        confirm = messagebox.askyesno(
            "Konfirmasi Hapus",
            f"Yakin ingin menghapus produk '{product['name']}' (SKU: {product['sku']})?",
        )
        if confirm:
            ok, msg = self.db.delete_product(prod_id)
            if ok:
                self._refresh_products_table()
            else:
                messagebox.showerror("Gagal", msg)

    def _generate_selected_barcode(self) -> None:
        prod_id = self._get_selected_product_id()
        if prod_id is None:
            return
        product = self.db.get_product_by_id(prod_id)
        if not product:
            return

        try:
            img_path = generate_barcode_image(
                sku=product["sku"],
                product_name=product["name"],
                sell_price=float(product["sell_price"]),
            )
            BarcodePreviewDialog(self, product, img_path)
        except Exception as exc:
            messagebox.showerror("Gagal Membuat Barcode", f"Terjadi kesalahan: {exc}")

    def _download_excel_template(self) -> None:
        filepath = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
            initialfile="Template_Impor_Produk_KIRA.xlsx",
            title="Simpan Template Impor Produk",
        )
        if not filepath:
            return
        try:
            create_product_import_template(filepath)
            messagebox.showinfo(
                "Template Tersimpan",
                f"Template Excel berhasil dibuat di:\n{filepath}",
            )
        except Exception as exc:
            messagebox.showerror("Gagal", f"Tidak dapat membuat template: {exc}")

    def _import_products_excel(self) -> None:
        filepath = filedialog.askopenfilename(
            filetypes=[("Excel Workbook", "*.xlsx")],
            title="Pilih File Excel Daftar Produk",
        )
        if not filepath:
            return
        try:
            valid_items, errors = parse_product_import_excel(filepath)
            if not valid_items:
                err_msg = "\n".join(errors[:8]) if errors else "Tidak ada baris data valid."
                messagebox.showerror("Impor Gagal", f"Data produk gagal diimpor:\n{err_msg}")
                return

            inserted, updated = self.db.bulk_upsert_products(valid_items)
            self._refresh_products_table()

            summary_msg = (
                f"Impor selesai!\n"
                f"• Produk baru ditambahkan : {inserted}\n"
                f"• Produk lama diperbarui   : {updated}"
            )
            if errors:
                summary_msg += f"\n• Baris dilewati (error)   : {len(errors)}"
            messagebox.showinfo("Hasil Impor Excel", summary_msg)
        except Exception as exc:
            messagebox.showerror("Gagal Mengimpor Excel", str(exc))

    # ==================== HALAMAN 3: DASHBOARD, GRAFIK & EXCEL ====================

    def show_dashboard_page(self) -> None:
        self._set_active_nav("dashboard")
        self._clear_main_area()

        scroll = ctk.CTkScrollableFrame(self.main_area, corner_radius=0, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure((0, 1, 2, 3), weight=1)

        summary = self.db.get_today_summary()
        cards_data = [
            ("Omzet Hari Ini", format_rupiah(summary["omzet"]), BRAND_ORANGE),
            ("Transaksi Hari Ini", f"{summary['total_transactions']} Nota", "#334155"),
            ("Estimasi Laba Bersih", format_rupiah(summary["net_profit"]), BRAND_GREEN),
            ("Produk dengan Stok < 5", f"{summary['low_stock_count']} Produk", "#DC2626"),
        ]

        for idx, (title, value_str, color) in enumerate(cards_data):
            card = ctk.CTkFrame(scroll, corner_radius=12)
            card.grid(row=0, column=idx, sticky="ew", padx=6, pady=(0, 12))

            ctk.CTkLabel(
                card,
                text=title,
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#64748B",
            ).pack(anchor="w", padx=16, pady=(14, 4))

            ctk.CTkLabel(
                card,
                text=value_str,
                font=ctk.CTkFont(size=20, weight="bold"),
                text_color=color,
            ).pack(anchor="w", padx=16, pady=(0, 14))

        charts_frame = ctk.CTkFrame(scroll, corner_radius=12)
        charts_frame.grid(row=1, column=0, columnspan=4, sticky="ew", padx=6, pady=(0, 12))

        fig = Figure(figsize=(10.5, 3.8), dpi=100)
        fig.patch.set_facecolor("#F8FAFC")

        # Subplot 1: Tren Penjualan 7 Hari Terakhir
        ax1 = fig.add_subplot(121)
        trend_data = self.db.get_sales_trend(days=7)
        dates = [d["date_label"] for d in trend_data]
        omzet_vals = [d["omzet"] / 1000.0 for d in trend_data]
        profit_vals = [d["profit"] / 1000.0 for d in trend_data]

        x_pos = range(len(dates))
        ax1.bar(x_pos, omzet_vals, width=0.45, label="Omzet (Ribu Rp)", color=BRAND_ORANGE)
        ax1.plot(
            x_pos,
            profit_vals,
            marker="o",
            linewidth=2.2,
            label="Laba Bersih (Ribu Rp)",
            color=BRAND_GREEN,
        )
        ax1.set_title("Tren Penjualan 7 Hari Terakhir", fontsize=11, fontweight="bold")
        ax1.set_xticks(list(x_pos))
        ax1.set_xticklabels(dates, fontsize=9)
        ax1.set_ylabel("Ribu Rupiah", fontsize=9)
        ax1.grid(axis="y", linestyle="--", alpha=0.4)
        ax1.legend(fontsize=8)

        # Subplot 2: Produk terlaris
        ax2 = fig.add_subplot(122)
        ax2.set_title("5 Produk Terlaris (Jumlah)", fontsize=11, fontweight="bold")
        top_prods = self.db.get_top_products(limit=5)
        if top_prods:
            names = [p["product_name"][:18] for p in reversed(top_prods)]
            qtys = [int(p["total_qty"]) for p in reversed(top_prods)]
            bars = ax2.barh(names, qtys, color=BRAND_GREEN, height=0.55)
            ax2.set_xlabel("Jumlah Terjual", fontsize=9)
            ax2.grid(axis="x", linestyle="--", alpha=0.4)
            for bar in bars:
                w = bar.get_width()
                ax2.text(
                    w + 0.1,
                    bar.get_y() + bar.get_height() / 2,
                    f"{int(w)}",
                    va="center",
                    fontsize=8,
                )
        else:
            ax2.text(
                0.5,
                0.5,
                "Belum ada data penjualan",
                ha="center",
                va="center",
                fontsize=10,
                color="#64748B",
            )

        fig.tight_layout(pad=2.0)
        canvas = FigureCanvasTkAgg(fig, master=charts_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=10)

        report_card = ctk.CTkFrame(scroll, corner_radius=12)
        report_card.grid(row=2, column=0, columnspan=4, sticky="ew", padx=6, pady=(0, 12))

        ctk.CTkLabel(
            report_card,
            text="Laporan Transaksi & Ekspor Excel (.xlsx)",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(14, 8))

        controls = ctk.CTkFrame(report_card, fg_color="transparent")
        controls.pack(fill="x", padx=16, pady=(0, 12))

        today_str = datetime.now().strftime("%Y-%m-%d")
        first_day_month = datetime.now().strftime("%Y-%m-01")

        ctk.CTkLabel(controls, text="Dari Tanggal:").pack(side="left", padx=(0, 6))
        self.rep_start_entry = ctk.CTkEntry(controls, width=120)
        self.rep_start_entry.insert(0, first_day_month)
        self.rep_start_entry.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(controls, text="Sampai Tanggal:").pack(side="left", padx=(0, 6))
        self.rep_end_entry = ctk.CTkEntry(controls, width=120)
        self.rep_end_entry.insert(0, today_str)
        self.rep_end_entry.pack(side="left", padx=(0, 12))

        ctk.CTkButton(
            controls,
            text="Tampilkan",
            width=100,
            fg_color=BRAND_ORANGE,
            hover_color=BRAND_ORANGE_HOVER,
            command=self._load_report_table,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            controls,
            text="Ekspor ke Excel (.xlsx)",
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(weight="bold"),
            command=self._export_report_excel,
        ).pack(side="right")

        tx_tree_frame = ctk.CTkFrame(report_card, fg_color="transparent")
        tx_tree_frame.pack(fill="x", padx=16, pady=(0, 14))
        tx_tree_frame.grid_columnconfigure(0, weight=1)
        tx_tree_frame.grid_rowconfigure(0, weight=1)

        tx_cols = ("invoice", "date", "cashier", "method", "total", "profit")
        self.tx_tree = ttk.Treeview(
            tx_tree_frame, columns=tx_cols, show="headings", height=7
        )
        tx_headers = {
            "invoice": ("No. Nota", 160),
            "date": ("Tanggal & Waktu", 170),
            "cashier": ("Kasir", 150),
            "method": ("Metode Bayar", 120),
            "total": ("Total Bayar", 140),
            "profit": ("Laba Bersih", 140),
        }
        for cid, (htext, w) in tx_headers.items():
            self.tx_tree.heading(cid, text=htext)
            self.tx_tree.column(cid, width=w, anchor="w")
        tx_vertical_scrollbar = ttk.Scrollbar(
            tx_tree_frame, orient="vertical", command=self.tx_tree.yview
        )
        tx_horizontal_scrollbar = ttk.Scrollbar(
            tx_tree_frame, orient="horizontal", command=self.tx_tree.xview
        )
        self.tx_tree.configure(
            yscrollcommand=tx_vertical_scrollbar.set,
            xscrollcommand=tx_horizontal_scrollbar.set,
        )
        self.tx_tree.grid(row=0, column=0, sticky="nsew")
        tx_vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        tx_horizontal_scrollbar.grid(row=1, column=0, sticky="ew")

        self._load_report_table()

    def _load_report_table(self) -> None:
        for item in self.tx_tree.get_children():
            self.tx_tree.delete(item)

        start_d = self.rep_start_entry.get().strip()
        end_d = self.rep_end_entry.get().strip()
        try:
            transactions = self.db.get_transactions_by_date_range(start_d, end_d)
        except Exception as exc:
            messagebox.showerror("Format Tanggal Salah", f"Gunakan format YYYY-MM-DD.\nDetail: {exc}")
            return

        for tx in transactions:
            self.tx_tree.insert(
                "",
                "end",
                values=(
                    tx["invoice_no"],
                    tx["transaction_date"],
                    tx["cashier_name"],
                    tx["payment_method"],
                    format_rupiah(tx["total_amount"]),
                    format_rupiah(tx["profit"]),
                ),
            )

    def _export_report_excel(self) -> None:
        start_d = self.rep_start_entry.get().strip()
        end_d = self.rep_end_entry.get().strip()
        transactions = self.db.get_transactions_by_date_range(start_d, end_d)

        if not transactions:
            messagebox.showwarning(
                "Data Kosong",
                f"Tidak ada transaksi pada periode {start_d} s/d {end_d}.",
            )
            return

        filepath = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
            initialfile=f"Laporan_Penjualan_{start_d}_sd_{end_d}.xlsx",
            title="Simpan Laporan Penjualan Excel",
        )
        if not filepath:
            return

        try:
            export_sales_report_excel(transactions, start_d, end_d, filepath)
            if messagebox.askyesno(
                "Ekspor Berhasil",
                f"Laporan Excel berhasil disimpan ke:\n{filepath}\n\nBuka file sekarang?",
            ):
                open_pdf_file(filepath)
        except Exception as exc:
            messagebox.showerror("Gagal Mengekspor Excel", f"Terjadi kesalahan: {exc}")

    # ==================== HALAMAN 4: PENGATURAN TOKO ====================

    def show_settings_page(self) -> None:
        self._set_active_nav("settings")
        self._clear_main_area()

        card = ctk.CTkFrame(self.main_area, corner_radius=12)
        card.pack(fill="both", expand=True)

        ctk.CTkLabel(
            card,
            text="Pengaturan Identitas Toko & Struk Belanja",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).pack(anchor="w", padx=24, pady=(22, 16))

        settings = self.db.get_store_settings()
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=24)

        self.set_name = self._make_setting_input(
            form, "Nama Toko", settings.get("store_name", "")
        )
        self.set_address = self._make_setting_input(
            form, "Alamat Toko", settings.get("store_address", "")
        )
        self.set_phone = self._make_setting_input(
            form, "Nomor Telepon / WhatsApp", settings.get("store_phone", "")
        )
        self.set_footer = self._make_setting_input(
            form, "Pesan Footer Struk", settings.get("receipt_footer", "")
        )

        ctk.CTkButton(
            card,
            text="Simpan Pengaturan Toko",
            height=40,
            width=220,
            fg_color=BRAND_GREEN,
            hover_color=BRAND_GREEN_HOVER,
            font=ctk.CTkFont(weight="bold"),
            command=self._save_store_settings,
        ).pack(anchor="w", padx=24, pady=24)

    def _make_setting_input(
        self, parent: ctk.CTkFrame, label: str, initial_val: str
    ) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, font=ctk.CTkFont(size=12, weight="bold")).pack(
            anchor="w", pady=(10, 4)
        )
        entry = ctk.CTkEntry(parent, width=480, height=36)
        entry.insert(0, initial_val)
        entry.pack(anchor="w")
        return entry

    def _save_store_settings(self) -> None:
        self.db.update_store_settings(
            {
                "store_name": self.set_name.get().strip() or "KIRA",
                "store_address": self.set_address.get().strip(),
                "store_phone": self.set_phone.get().strip(),
                "receipt_footer": self.set_footer.get().strip(),
            }
        )
        messagebox.showinfo("Tersimpan", "Identitas toko berhasil diperbarui.")
        self._build_main_shell()


if __name__ == "__main__":
    app = PosUmkmApp()
    app.mainloop()