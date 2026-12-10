from math import isfinite
from typing import Any, Dict, List, Tuple

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill


def create_product_import_template(filepath: str) -> str:
    sample_data = [
        {
            "SKU": "8992001001",
            "Nama_Produk": "Susu UHT Full Cream 1L",
            "Kategori": "Minuman",
            "Harga_Modal": 16500,
            "Harga_Jual": 19500,
            "Stok": 20,
        },
        {
            "SKU": "8992001002",
            "Nama_Produk": "Mie Instan Goreng Dus",
            "Kategori": "Sembako",
            "Harga_Modal": 108000,
            "Harga_Jual": 118000,
            "Stok": 10,
        },
    ]
    df = pd.DataFrame(sample_data)
    with pd.ExcelWriter(filepath, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Template_Produk")
        worksheet = writer.sheets["Template_Produk"]

        header_fill = PatternFill(start_color="1B7339", end_color="1B7339", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)

        for col_idx, _column in enumerate(df.columns, start=1):
            cell = worksheet.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
            worksheet.column_dimensions[cell.column_letter].width = 22

    return filepath


def parse_product_import_excel(filepath: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    required_cols = {"SKU", "Nama_Produk", "Kategori", "Harga_Modal", "Harga_Jual", "Stok"}
    df = pd.read_excel(filepath, dtype={"SKU": str})
    df.columns = [str(c).strip() for c in df.columns]

    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(
            f"Format kolom Excel tidak sesuai. Kolom yang kurang: {', '.join(sorted(missing))}"
        )

    valid_items: List[Dict[str, Any]] = []
    errors: List[str] = []

    for idx, row in df.iterrows():
        excel_row_num = int(idx) + 2
        raw_sku = "" if pd.isna(row["SKU"]) else str(row["SKU"]).strip()
        if raw_sku.endswith(".0"):
            raw_sku = raw_sku[:-2]

        name = "" if pd.isna(row["Nama_Produk"]) else str(row["Nama_Produk"]).strip()
        category = "Umum" if pd.isna(row["Kategori"]) else str(row["Kategori"]).strip()

        if not raw_sku or not name:
            errors.append(f"Baris {excel_row_num}: SKU dan Nama_Produk tidak boleh kosong.")
            continue

        try:
            cost_price = float(row["Harga_Modal"]) if not pd.isna(row["Harga_Modal"]) else 0.0
            sell_price = float(row["Harga_Jual"]) if not pd.isna(row["Harga_Jual"]) else 0.0
            stock_value = float(row["Stok"]) if not pd.isna(row["Stok"]) else 0.0

            if not all(isfinite(value) for value in (cost_price, sell_price, stock_value)):
                errors.append(f"Baris {excel_row_num} ({name}): Harga dan stok harus berupa angka valid.")
                continue
            if (
                cost_price < 0
                or sell_price < 0
                or stock_value < 0
                or not cost_price.is_integer()
                or not sell_price.is_integer()
                or not stock_value.is_integer()
            ):
                errors.append(
                    f"Baris {excel_row_num} ({name}): Harga dan stok harus bilangan bulat non-negatif."
                )
                continue

            valid_items.append(
                {
                    "sku": raw_sku,
                    "name": name,
                    "category": category or "Umum",
                    "cost_price": int(cost_price),
                    "sell_price": int(sell_price),
                    "stock": int(stock_value),
                }
            )
        except (ValueError, TypeError):
            errors.append(f"Baris {excel_row_num} ({name}): Harga atau Stok harus berupa angka.")

    return valid_items, errors


def export_sales_report_excel(
    transactions: List[Dict[str, Any]],
    start_date: str,
    end_date: str,
    filepath: str,
) -> str:
    total_tx = len(transactions)
    total_omzet = sum(float(t["total_amount"]) for t in transactions)
    total_cost = sum(float(t["total_cost"]) for t in transactions)
    total_discount = sum(float(t["discount_amount"]) for t in transactions)
    total_profit = sum(float(t["profit"]) for t in transactions)

    payment_totals: Dict[str, float] = {}
    for t in transactions:
        method = t["payment_method"]
        payment_totals[method] = payment_totals.get(method, 0.0) + float(t["total_amount"])

    summary_rows = [
        {"Keterangan": "Periode Laporan", "Nilai": f"{start_date} s/d {end_date}"},
        {"Keterangan": "Jumlah Transaksi", "Nilai": total_tx},
        {"Keterangan": "Total Omzet Penjualan (Rp)", "Nilai": total_omzet},
        {"Keterangan": "Total Diskon Diberikan (Rp)", "Nilai": total_discount},
        {"Keterangan": "Total Modal / HPP (Rp)", "Nilai": total_cost},
        {"Keterangan": "Estimasi Laba Bersih (Rp)", "Nilai": total_profit},
        {"Keterangan": "", "Nilai": ""},
        {"Keterangan": "--- RINCIAN METODE PEMBAYARAN ---", "Nilai": ""},
    ]
    for method, amount in payment_totals.items():
        summary_rows.append({"Keterangan": f"Total Pembayaran {method} (Rp)", "Nilai": amount})

    df_summary = pd.DataFrame(summary_rows)

    tx_rows = [
        {
            "No_Nota": t["invoice_no"],
            "Tanggal_Waktu": t["transaction_date"],
            "Kasir": t["cashier_name"],
            "Subtotal": t["subtotal"],
            "Diskon": t["discount_amount"],
            "Total_Bayar": t["total_amount"],
            "Total_HPP": t["total_cost"],
            "Laba_Bersih": t["profit"],
            "Metode_Bayar": t["payment_method"],
            "Uang_Diterima": t["amount_paid"],
            "Kembalian": t["change_amount"],
        }
        for t in transactions
    ]
    df_tx = pd.DataFrame(tx_rows)

    item_rows: List[Dict[str, Any]] = []
    for t in transactions:
        for item in t.get("items", []):
            item_rows.append(
                {
                    "No_Nota": t["invoice_no"],
                    "Tanggal_Waktu": t["transaction_date"],
                    "SKU": item["sku"],
                    "Nama_Produk": item["product_name"],
                    "Qty": item["qty"],
                    "Harga_Modal_Satuan": item["cost_price"],
                    "Harga_Jual_Satuan": item["sell_price"],
                    "Subtotal_Penjualan": item["subtotal"],
                    "Laba_Item": (float(item["sell_price"]) - float(item["cost_price"]))
                    * int(item["qty"]),
                }
            )
    df_items = pd.DataFrame(item_rows)

    with pd.ExcelWriter(filepath, engine="openpyxl") as writer:
        df_summary.to_excel(writer, index=False, sheet_name="Ringkasan_Laba_Rugi")
        df_tx.to_excel(writer, index=False, sheet_name="Detail_Transaksi")
        df_items.to_excel(writer, index=False, sheet_name="Rincian_Item_Terjual")

        header_fill = PatternFill(start_color="1B7339", end_color="1B7339", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)

        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            for col in ws.columns:
                max_len = 0
                col_letter = col[0].column_letter
                for row_idx, cell in enumerate(col, start=1):
                    if row_idx == 1:
                        cell.fill = header_fill
                        cell.font = header_font
                        cell.alignment = Alignment(horizontal="center")
                    val_str = str(cell.value or "")
                    if len(val_str) > max_len:
                        max_len = len(val_str)
                ws.column_dimensions[col_letter].width = min(max_len + 5, 40)

    return filepath