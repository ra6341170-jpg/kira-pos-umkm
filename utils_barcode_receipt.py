import os
import platform
import subprocess
from typing import Any, Dict, Optional

import barcode
from barcode.writer import ImageWriter
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def find_logo_path() -> Optional[str]:
    """Mencari file logo aplikasi secara otomatis di folder proyek atau assets."""
    candidates = [
        os.path.join(BASE_DIR, "assets", "logo.png"),
        os.path.join(BASE_DIR, "assets", "logo.jpg"),
        os.path.join(BASE_DIR, "assets", "logo.jpeg"),
        os.path.join(BASE_DIR, "logo.png"),
        os.path.join(BASE_DIR, "logo.jpg"),
        os.path.join(BASE_DIR, "logo.jpeg"),
        os.path.join(BASE_DIR, "assets", "Gemini_Generated_Image_75k4sp75k4sp75k4.jpg"),
        os.path.join(BASE_DIR, "Gemini_Generated_Image_75k4sp75k4sp75k4.jpg"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def format_rupiah(amount: float) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


def generate_barcode_image(
    sku: str,
    product_name: str = "",
    sell_price: float = 0,
    output_dir: Optional[str] = None,
) -> str:
    if output_dir is None:
        output_dir = os.path.join(BASE_DIR, "assets", "barcodes")
    output_dir = os.path.abspath(output_dir)
    os.makedirs(output_dir, exist_ok=True)
    clean_sku = "".join(c for c in sku.strip() if c.isalnum() or c in "-_")
    if not clean_sku:
        raise ValueError("Kode SKU tidak valid untuk dibuat barcode.")

    code128 = barcode.get("code128", sku.strip(), writer=ImageWriter())
    raw_base_path = os.path.join(output_dir, f"raw_{clean_sku}")
    saved_raw_path = code128.save(
        raw_base_path,
        options={
            "module_width": 0.35,
            "module_height": 14.0,
            "font_size": 10,
            "text_distance": 4.0,
            "quiet_zone": 3.0,
        },
    )

    barcode_img = Image.open(saved_raw_path).convert("RGB")
    header_height = 52 if product_name else 10
    final_width = max(barcode_img.width, 320)
    final_height = barcode_img.height + header_height

    canvas_img = Image.new("RGB", (final_width, final_height), "white")
    draw = ImageDraw.Draw(canvas_img)
    font = ImageFont.load_default()

    if product_name:
        title_text = product_name[:34]
        price_text = format_rupiah(sell_price) if sell_price > 0 else ""
        draw.text((16, 10), title_text, fill="black", font=font)
        if price_text:
            draw.text((16, 28), price_text, fill="black", font=font)

    paste_x = (final_width - barcode_img.width) // 2
    canvas_img.paste(barcode_img, (paste_x, header_height))

    final_path = os.path.join(output_dir, f"barcode_{clean_sku}.png")
    canvas_img.save(final_path)

    if os.path.exists(saved_raw_path):
        os.remove(saved_raw_path)

    return final_path


def generate_receipt_pdf(
    receipt_data: Dict[str, Any],
    store_info: Dict[str, str],
    paper_width_mm: int = 58,
    output_dir: Optional[str] = None,
) -> str:
    if output_dir is None:
        output_dir = os.path.join(BASE_DIR, "receipts")
    output_dir = os.path.abspath(output_dir)
    os.makedirs(output_dir, exist_ok=True)
    paper_width_mm = 80 if int(paper_width_mm) >= 80 else 58
    width = paper_width_mm * mm

    logo_path = find_logo_path()
    logo_extra_mm = 21 if logo_path else 0

    items = receipt_data.get("items", [])
    estimated_height_mm = 95 + logo_extra_mm + (len(items) * 11)
    height = max(115, estimated_height_mm) * mm

    filename = f"{receipt_data['invoice_no']}_{paper_width_mm}mm.pdf"
    filepath = os.path.join(output_dir, filename)

    c = canvas.Canvas(filepath, pagesize=(width, height))
    margin = 4 * mm
    y = height - (6 * mm)

    font_size_title = 10 if paper_width_mm == 80 else 8.5
    font_size_body = 8 if paper_width_mm == 80 else 7
    line_step = 4.2 * mm if paper_width_mm == 80 else 3.6 * mm

    def draw_centered(text: str, font_name: str = "Helvetica", size: float = font_size_body) -> None:
        nonlocal y
        c.setFont(font_name, size)
        c.drawCentredString(width / 2, y, text)
        y -= line_step

    def draw_left_right(
        left_text: str,
        right_text: str,
        font_name: str = "Helvetica",
        size: float = font_size_body,
    ) -> None:
        nonlocal y
        c.setFont(font_name, size)
        c.drawString(margin, y, left_text)
        c.drawRightString(width - margin, y, right_text)
        y -= line_step

    def draw_divider() -> None:
        nonlocal y
        c.setDash(2, 2)
        c.line(margin, y + 1.5 * mm, width - margin, y + 1.5 * mm)
        c.setDash()
        y -= 2.5 * mm

    # Logo Toko di Puncak Struk (jika file logo tersedia)
    if logo_path:
        with Image.open(logo_path) as source:
            logo = source.convert("RGBA")
            logo_bounds = logo.getchannel("A").getbbox()
            if logo_bounds:
                logo = logo.crop(logo_bounds)

        max_logo_width = 20 * mm
        max_logo_height = 16 * mm
        logo_scale = min(
            max_logo_width / logo.width,
            max_logo_height / logo.height,
        )
        logo_width = logo.width * logo_scale
        logo_height = logo.height * logo_scale
        c.drawImage(
            ImageReader(logo),
            (width - logo_width) / 2,
            y - logo_height,
            width=logo_width,
            height=logo_height,
            mask="auto",
        )
        y -= logo_height + (1.5 * mm)

    # Header Toko
    draw_centered(store_info.get("store_name", "TOKO UMKM").upper(), "Helvetica-Bold", font_size_title)
    address = store_info.get("store_address", "")
    if address:
        draw_centered(address[:42], "Helvetica", font_size_body - 0.5)
    phone = store_info.get("store_phone", "")
    if phone:
        draw_centered(f"Telp: {phone}", "Helvetica", font_size_body - 0.5)

    y -= 1 * mm
    draw_divider()

    # Info Nota & Kasir
    draw_left_right("No Nota:", receipt_data["invoice_no"])
    draw_left_right("Waktu:", receipt_data["transaction_date"])
    draw_left_right("Kasir:", receipt_data["cashier_name"])
    draw_divider()

    # Daftar Barang
    max_name_chars = 32 if paper_width_mm == 80 else 22
    for item in items:
        c.setFont("Helvetica-Bold", font_size_body)
        c.drawString(margin, y, item["product_name"][:max_name_chars])
        y -= line_step * 0.9

        qty_price = f"{item['qty']} x {format_rupiah(item['sell_price'])}"
        item_total = format_rupiah(item["subtotal"])
        draw_left_right(qty_price, item_total, "Helvetica", font_size_body)

    draw_divider()

    # Ringkasan Pembayaran
    draw_left_right("Subtotal", format_rupiah(receipt_data["subtotal"]))
    if receipt_data.get("discount_amount", 0) > 0:
        draw_left_right("Diskon", f"- {format_rupiah(receipt_data['discount_amount'])}")

    draw_left_right(
        "TOTAL BAYAR",
        format_rupiah(receipt_data["total_amount"]),
        "Helvetica-Bold",
        font_size_body + 1,
    )
    draw_left_right(f"Bayar ({receipt_data['payment_method']})", format_rupiah(receipt_data["amount_paid"]))
    if receipt_data.get("change_amount", 0) > 0:
        draw_left_right("Kembalian", format_rupiah(receipt_data["change_amount"]), "Helvetica-Bold")

    y -= 1 * mm
    draw_divider()

    # Footer Struk
    footer_msg = store_info.get("receipt_footer", "Terima kasih telah berbelanja!")
    draw_centered(footer_msg[:42], "Helvetica-Oblique", font_size_body)
    draw_centered("Barang yang sudah dibeli tidak dapat ditukar", "Helvetica", font_size_body - 1)

    c.showPage()
    c.save()
    return filepath


def open_pdf_file(filepath: str) -> None:
    abs_path = os.path.abspath(filepath)
    system_name = platform.system()
    if system_name == "Windows":
        os.startfile(abs_path)  # type: ignore[attr-defined]
    elif system_name == "Darwin":
        subprocess.run(["open", abs_path], check=False)
    else:
        subprocess.run(["xdg-open", abs_path], check=False)