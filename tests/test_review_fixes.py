import hashlib
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pandas as pd
import utils_barcode_receipt
from PIL import Image, ImageDraw
from database import DatabaseManager, calculate_discount_amount
from main import parse_discount_percent, parse_rupiah_amount
from utils_barcode_receipt import generate_barcode_image, generate_receipt_pdf
from utils_excel import parse_product_import_excel


class ReviewFixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(os.path.join(self.temp_dir.name, "test.db"))

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_seeded_user_must_change_password(self) -> None:
        user = self.db.authenticate_user("admin", "admin123")
        self.assertIsNotNone(user)
        self.assertEqual(user["must_change_password"], 1)

        self.db.update_password(user["id"], "new-secure-pass")
        self.assertIsNone(self.db.authenticate_user("admin", "admin123"))
        updated_user = self.db.authenticate_user("admin", "new-secure-pass")
        self.assertEqual(updated_user["must_change_password"], 0)

    def test_legacy_password_is_upgraded_on_successful_login(self) -> None:
        legacy_hash = hashlib.sha256(b"kasir123").hexdigest()
        with self.db.get_connection() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 1 "
                "WHERE username = 'kasir'",
                (legacy_hash,),
            )

        user = self.db.authenticate_user("kasir", "kasir123")
        self.assertEqual(user["must_change_password"], 1)
        with self.db.get_connection() as conn:
            stored_hash = conn.execute(
                "SELECT password_hash FROM users WHERE username = 'kasir'"
            ).fetchone()["password_hash"]
        self.assertTrue(stored_hash.startswith("pbkdf2_sha256$"))

    def test_existing_database_schema_is_migrated(self) -> None:
        legacy_hash = hashlib.sha256(b"admin123").hexdigest()
        with self.db.get_connection() as conn:
            conn.execute("ALTER TABLE users DROP COLUMN must_change_password")
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE username = 'admin'",
                (legacy_hash,),
            )

        migrated_db = DatabaseManager(self.db.db_path)
        user = migrated_db.authenticate_user("admin", "admin123")
        self.assertEqual(user["must_change_password"], 1)

    def test_invoice_numbers_advance_and_invalid_quantity_is_rejected(self) -> None:
        product = self.db.get_product_by_sku("8991001001")
        cart_item = {
            "product_id": product["id"],
            "name": product["name"],
            "qty": 1,
        }
        transactions = [
            self.db.create_transaction(
                "Kasir",
                [cart_item],
                "nominal",
                0,
                "Tunai",
                70000,
            )
            for _ in range(2)
        ]
        self.assertTrue(all(ok for ok, _ in transactions))
        self.assertEqual(
            [result["invoice_no"][-4:] for _, result in transactions],
            ["0001", "0002"],
        )

        invalid_item = dict(cart_item, qty=0)
        ok, message = self.db.create_transaction(
            "Kasir",
            [invalid_item],
            "nominal",
            0,
            "Tunai",
            0,
        )
        self.assertFalse(ok)
        self.assertIn("bilangan bulat positif", message)

    def test_currency_input_rejects_ambiguous_values(self) -> None:
        self.assertEqual(parse_rupiah_amount("15.000"), 15000)
        with self.assertRaises(ValueError):
            parse_rupiah_amount("1.5")
        self.assertEqual(parse_discount_percent("10,5"), 10.5)
        with self.assertRaises(ValueError):
            parse_discount_percent("nan")
        self.assertEqual(calculate_discount_amount(100, "percent", 10.5), 11)

    def test_fractional_percent_discount_rounds_to_whole_rupiah(self) -> None:
        self.db.add_product("ROUND-1", "Produk tes", "Umum", 40, 100, 2)
        product = self.db.get_product_by_sku("ROUND-1")
        ok, receipt = self.db.create_transaction(
            "Kasir",
            [{"product_id": product["id"], "name": product["name"], "qty": 1}],
            "percent",
            10.5,
            "Tunai",
            100,
        )
        self.assertTrue(ok)
        self.assertEqual(receipt["discount_amount"], 11)
        self.assertEqual(receipt["total_amount"], 89)

    def test_concurrent_checkouts_get_unique_invoice_numbers(self) -> None:
        product = self.db.get_product_by_sku("8991001001")

        def create_sale(cashier: str):
            return self.db.create_transaction(
                cashier,
                [{"product_id": product["id"], "name": product["name"], "qty": 1}],
                "nominal",
                0,
                "Tunai",
                70000,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(create_sale, ("Kasir A", "Kasir B")))

        self.assertTrue(all(ok for ok, _ in results))
        invoice_numbers = [result["invoice_no"] for _, result in results]
        self.assertEqual(len(set(invoice_numbers)), 2)

    def test_default_generated_files_stay_with_project(self) -> None:
        with patch.object(utils_barcode_receipt, "BASE_DIR", self.temp_dir.name):
            assets_dir = os.path.join(self.temp_dir.name, "assets")
            os.makedirs(assets_dir, exist_ok=True)
            logo = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
            ImageDraw.Draw(logo).rectangle((35, 35, 65, 65), fill=(20, 120, 60, 255))
            logo.save(os.path.join(assets_dir, "logo.png"))

            receipt = {
                "invoice_no": "INV-TEST",
                "transaction_date": "2026-12-08 17:00:00",
                "cashier_name": "Kasir",
                "items": [],
                "subtotal": 0,
                "discount_amount": 0,
                "total_amount": 0,
                "payment_method": "Tunai",
                "amount_paid": 0,
                "change_amount": 0,
            }
            store = {"store_name": "KIRA"}
            pdf_path = generate_receipt_pdf(receipt, store)
            barcode_path = generate_barcode_image("TEST-001")

        self.assertTrue(pdf_path.startswith(os.path.join(self.temp_dir.name, "receipts")))
        self.assertTrue(barcode_path.startswith(os.path.join(self.temp_dir.name, "assets", "barcodes")))
        self.assertTrue(os.path.isfile(pdf_path))
        self.assertTrue(os.path.isfile(barcode_path))
        with open(pdf_path, "rb") as pdf_file:
            self.assertIn(b"/Subtype /Image", pdf_file.read())

    def test_import_rejects_fractional_stock_and_prices(self) -> None:
        workbook_path = os.path.join(self.temp_dir.name, "products.xlsx")
        pd.DataFrame(
            [
                {
                    "SKU": "TEST-1",
                    "Nama_Produk": "Produk pecahan",
                    "Kategori": "Umum",
                    "Harga_Modal": 100.5,
                    "Harga_Jual": 150,
                    "Stok": 2,
                },
                {
                    "SKU": "TEST-2",
                    "Nama_Produk": "Produk normal",
                    "Kategori": "Umum",
                    "Harga_Modal": 100,
                    "Harga_Jual": 150,
                    "Stok": 2,
                },
            ]
        ).to_excel(workbook_path, index=False)

        valid_items, errors = parse_product_import_excel(workbook_path)
        self.assertEqual([item["sku"] for item in valid_items], ["TEST-2"])
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
