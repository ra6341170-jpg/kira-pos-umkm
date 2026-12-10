import hashlib
import hmac
import math
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "kasir_umkm.db")


def calculate_discount_amount(
    subtotal: float,
    discount_type: str,
    discount_value: float,
) -> int:
    subtotal_value = Decimal(str(subtotal))
    discount = Decimal(str(discount_value))
    if discount_type == "percent":
        discount = subtotal_value * discount / Decimal(100)
    discount = min(max(discount, Decimal(0)), subtotal_value)
    return int(discount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class DatabaseManager:
    PASSWORD_ITERATIONS = 600_000

    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, factory=ClosingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    @staticmethod
    def hash_password(password: str) -> str:
        salt = secrets.token_bytes(16)
        password_hash = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            DatabaseManager.PASSWORD_ITERATIONS,
        )
        return f"pbkdf2_sha256${DatabaseManager.PASSWORD_ITERATIONS}${salt.hex()}${password_hash.hex()}"

    @staticmethod
    def _legacy_hash_password(password: str) -> str:
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    @staticmethod
    def _verify_password(password: str, stored_hash: str) -> bool:
        try:
            algorithm, iterations, salt_hex, hash_hex = stored_hash.split("$", 3)
            if algorithm != "pbkdf2_sha256":
                return False
            actual_hash = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                bytes.fromhex(salt_hex),
                int(iterations),
            )
            return hmac.compare_digest(actual_hash.hex(), hash_hex)
        except (ValueError, TypeError):
            return False

    def init_db(self) -> None:
        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Tabel Pengguna (Admin & Kasir)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin', 'kasir')),
                    must_change_password INTEGER NOT NULL DEFAULT 0
                )
            """)

            # Tabel Pengaturan Toko UMKM
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

            # Tabel Produk & Stok
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sku TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    cost_price REAL NOT NULL DEFAULT 0,
                    sell_price REAL NOT NULL DEFAULT 0,
                    stock INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # Tabel Header Transaksi Penjualan
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_no TEXT UNIQUE NOT NULL,
                    transaction_date TEXT NOT NULL,
                    cashier_name TEXT NOT NULL,
                    subtotal REAL NOT NULL,
                    discount_type TEXT NOT NULL DEFAULT 'nominal',
                    discount_value REAL NOT NULL DEFAULT 0,
                    discount_amount REAL NOT NULL DEFAULT 0,
                    total_amount REAL NOT NULL,
                    total_cost REAL NOT NULL,
                    profit REAL NOT NULL,
                    payment_method TEXT NOT NULL,
                    amount_paid REAL NOT NULL,
                    change_amount REAL NOT NULL
                )
            """)

            # Tabel Detail Item Transaksi
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS transaction_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transaction_id INTEGER NOT NULL,
                    product_id INTEGER,
                    sku TEXT NOT NULL,
                    product_name TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    cost_price REAL NOT NULL,
                    sell_price REAL NOT NULL,
                    subtotal REAL NOT NULL,
                    FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE
                )
            """)

            self._upgrade_schema(cursor)
            self._seed_initial_data(cursor)
            conn.commit()

    @staticmethod
    def _upgrade_schema(cursor: sqlite3.Cursor) -> None:
        cursor.execute("PRAGMA table_info(users)")
        user_columns = {row["name"] for row in cursor.fetchall()}
        if "must_change_password" not in user_columns:
            cursor.execute(
                "ALTER TABLE users ADD COLUMN must_change_password "
                "INTEGER NOT NULL DEFAULT 0"
            )

        cursor.execute(
            """
            UPDATE users
            SET must_change_password = 1
            WHERE (username = 'admin' AND password_hash = ?)
               OR (username = 'kasir' AND password_hash = ?)
            """,
            (
                DatabaseManager._legacy_hash_password("admin123"),
                DatabaseManager._legacy_hash_password("kasir123"),
            ),
        )

    def _seed_initial_data(self, cursor: sqlite3.Cursor) -> None:
        # 1. Seed Akun Default
        cursor.execute("SELECT COUNT(*) FROM users")
        if cursor.fetchone()[0] == 0:
            default_users = [
                ("admin", self.hash_password("admin123"), "Owner UMKM", "admin", 1),
                ("kasir", self.hash_password("kasir123"), "Kasir Utama", "kasir", 1),
            ]
            cursor.executemany(
                """
                INSERT INTO users (
                    username, password_hash, full_name, role, must_change_password
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                default_users,
            )

        # 2. Seed Pengaturan Toko Default
        default_settings = {
            "store_name": "KIRA",
            "store_address": "Jl. Merdeka No. 45, Pematangsiantar",
            "store_phone": "0812-3456-7890",
            "receipt_footer": "Terima kasih telah berbelanja!",
        }
        for key, value in default_settings.items():
            cursor.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        cursor.execute(
            "UPDATE settings SET value = 'KIRA' "
            "WHERE key = 'store_name' AND value = 'TOKO MAJU BERSAMA UMKM'",
        )

        # 3. Seed 5 Produk Contoh
        cursor.execute("SELECT COUNT(*) FROM products")
        if cursor.fetchone()[0] == 0:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            dummy_products = [
                ("8991001001", "Beras Premium 5kg", "Sembako", 62000, 70000, 15, now_str, now_str),
                ("8991001002", "Minyak Goreng Kita 1L", "Sembako", 14500, 17000, 24, now_str, now_str),
                ("8991001003", "Gula Pasir Putih 1kg", "Sembako", 15000, 17500, 4, now_str, now_str),
                ("8991001004", "Kopi Bubuk Robusta 200g", "Minuman", 18000, 23000, 12, now_str, now_str),
                ("8991001005", "Teh Celup Melati Isi 25", "Minuman", 6500, 8500, 3, now_str, now_str),
            ]
            cursor.executemany(
                """
                INSERT INTO products (sku, name, category, cost_price, sell_price, stock, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                dummy_products,
            )

    # ==================== AUTENTIKASI & PENGATURAN ====================

    def authenticate_user(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, username, password_hash, full_name, role, must_change_password
                FROM users
                WHERE username = ?
                """,
                (username.strip(),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            stored_hash = row["password_hash"]
            if stored_hash.startswith("pbkdf2_sha256$"):
                valid_password = self._verify_password(password, stored_hash)
            else:
                normalized_password = password.strip()
                valid_password = hmac.compare_digest(
                    self._legacy_hash_password(normalized_password),
                    stored_hash,
                )
                if valid_password:
                    cursor.execute(
                        "UPDATE users SET password_hash = ? WHERE id = ?",
                        (self.hash_password(normalized_password), row["id"]),
                    )

            if not valid_password:
                return None

            user = dict(row)
            user.pop("password_hash")
            return user

    def update_password(self, user_id: int, new_password: str) -> None:
        if len(new_password.strip()) < 8:
            raise ValueError("Password harus memiliki minimal 8 karakter.")
        with self.get_connection() as conn:
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, must_change_password = 0
                WHERE id = ?
                """,
                (self.hash_password(new_password), user_id),
            )
            conn.commit()

    def get_store_settings(self) -> Dict[str, str]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT key, value FROM settings")
            return {row["key"]: row["value"] for row in cursor.fetchall()}

    def update_store_settings(self, new_settings: Dict[str, str]) -> None:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            for key, value in new_settings.items():
                cursor.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (key, value.strip()),
                )
            conn.commit()

    # ==================== MANAJEMEN PRODUK & STOK ====================

    def get_all_products(self, search_query: str = "", category: str = "Semua") -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            sql = "SELECT * FROM products WHERE 1=1"
            params: List[Any] = []

            if search_query.strip():
                sql += " AND (sku LIKE ? OR name LIKE ?)"
                keyword = f"%{search_query.strip()}%"
                params.extend([keyword, keyword])

            if category and category != "Semua":
                sql += " AND category = ?"
                params.append(category)

            sql += " ORDER BY name ASC"
            cursor.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_categories(self) -> List[str]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT category FROM products ORDER BY category ASC")
            return [row["category"] for row in cursor.fetchall()]

    def get_product_by_sku(self, sku: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM products WHERE sku = ?", (sku.strip(),))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_product_by_id(self, product_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM products WHERE id = ?", (product_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def _product_values_error(
        cost_price: float,
        sell_price: float,
        stock: int,
    ) -> Optional[str]:
        try:
            values = (float(cost_price), float(sell_price), float(stock))
        except (TypeError, ValueError):
            return "Harga dan stok harus berupa angka valid."
        if not all(math.isfinite(value) for value in values):
            return "Harga dan stok harus berupa angka valid."
        if any(value < 0 for value in values):
            return "Harga dan stok tidak boleh bernilai negatif."
        if not all(value.is_integer() for value in values):
            return "Harga dan stok harus berupa bilangan bulat."
        return None

    def add_product(
        self,
        sku: str,
        name: str,
        category: str,
        cost_price: float,
        sell_price: float,
        stock: int,
    ) -> Tuple[bool, str]:
        sku = sku.strip()
        name = name.strip()
        category = category.strip() or "Umum"

        if not sku or not name:
            return False, "Kode SKU dan Nama Produk wajib diisi."
        values_error = self._product_values_error(cost_price, sell_price, stock)
        if values_error:
            return False, values_error

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO products (sku, name, category, cost_price, sell_price, stock, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sku, name, category, cost_price, sell_price, stock, now_str, now_str),
                )
                conn.commit()
            return True, "Produk berhasil ditambahkan."
        except sqlite3.IntegrityError:
            return False, f"Kode SKU '{sku}' sudah terdaftar pada produk lain."

    def update_product(
        self,
        product_id: int,
        sku: str,
        name: str,
        category: str,
        cost_price: float,
        sell_price: float,
        stock: int,
    ) -> Tuple[bool, str]:
        sku = sku.strip()
        name = name.strip()
        category = category.strip() or "Umum"

        if not sku or not name:
            return False, "Kode SKU dan Nama Produk wajib diisi."
        values_error = self._product_values_error(cost_price, sell_price, stock)
        if values_error:
            return False, values_error

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE products
                    SET sku = ?, name = ?, category = ?, cost_price = ?, sell_price = ?, stock = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (sku, name, category, cost_price, sell_price, stock, now_str, product_id),
                )
                conn.commit()
            return True, "Data produk berhasil diperbarui."
        except sqlite3.IntegrityError:
            return False, f"Kode SKU '{sku}' sudah digunakan produk lain."

    def delete_product(self, product_id: int) -> Tuple[bool, str]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM products WHERE id = ?", (product_id,))
            conn.commit()
            if cursor.rowcount > 0:
                return True, "Produk berhasil dihapus."
            return False, "Produk tidak ditemukan."

    def bulk_upsert_products(self, items: List[Dict[str, Any]]) -> Tuple[int, int]:
        inserted = 0
        updated = 0
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with self.get_connection() as conn:
            cursor = conn.cursor()
            for item in items:
                values_error = self._product_values_error(
                    item["cost_price"],
                    item["sell_price"],
                    item["stock"],
                )
                if values_error:
                    raise ValueError(f"{item.get('name', 'Produk')}: {values_error}")
                cursor.execute("SELECT id FROM products WHERE sku = ?", (item["sku"],))
                existing = cursor.fetchone()
                if existing:
                    cursor.execute(
                        """
                        UPDATE products
                        SET name = ?, category = ?, cost_price = ?, sell_price = ?, stock = ?, updated_at = ?
                        WHERE sku = ?
                        """,
                        (
                            item["name"],
                            item["category"],
                            item["cost_price"],
                            item["sell_price"],
                            item["stock"],
                            now_str,
                            item["sku"],
                        ),
                    )
                    updated += 1
                else:
                    cursor.execute(
                        """
                        INSERT INTO products (sku, name, category, cost_price, sell_price, stock, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["sku"],
                            item["name"],
                            item["category"],
                            item["cost_price"],
                            item["sell_price"],
                            item["stock"],
                            now_str,
                            now_str,
                        ),
                    )
                    inserted += 1
            conn.commit()
        return inserted, updated

    def get_low_stock_products(self, threshold: int = 5) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM products WHERE stock < ? ORDER BY stock ASC, name ASC",
                (threshold,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ==================== TRANSAKSI KASIR ====================

    def generate_invoice_no(self) -> str:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            return self._generate_invoice_no(cursor)

    @staticmethod
    def _generate_invoice_no(cursor: sqlite3.Cursor) -> str:
        today_prefix = datetime.now().strftime("INV-%Y%m%d-")
        cursor.execute(
            """
            SELECT COALESCE(MAX(CAST(SUBSTR(invoice_no, ?) AS INTEGER)), 0)
            FROM transactions
            WHERE invoice_no LIKE ?
            """,
            (len(today_prefix) + 1, f"{today_prefix}%"),
        )
        sequence = cursor.fetchone()[0] + 1
        return f"{today_prefix}{sequence:04d}"

    def create_transaction(
        self,
        cashier_name: str,
        cart_items: List[Dict[str, Any]],
        discount_type: str,
        discount_value: float,
        payment_method: str,
        amount_paid: float,
    ) -> Tuple[bool, Any]:
        if not cart_items:
            return False, "Keranjang belanja masih kosong."
        if discount_type not in ("nominal", "percent"):
            return False, "Jenis diskon tidak valid."
        try:
            discount_value = float(discount_value)
            amount_paid = float(amount_paid)
        except (TypeError, ValueError):
            return False, "Nominal pembayaran atau diskon tidak valid."
        if not math.isfinite(discount_value) or not math.isfinite(amount_paid):
            return False, "Nominal pembayaran atau diskon tidak valid."
        if discount_value < 0 or amount_paid < 0:
            return False, "Nominal pembayaran dan diskon tidak boleh negatif."

        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            subtotal = 0.0
            total_cost = 0.0
            verified_items: List[Dict[str, Any]] = []

            for item in cart_items:
                quantity = int(item["qty"])
                if quantity <= 0 or float(item["qty"]) != quantity:
                    conn.rollback()
                    return False, "Jumlah produk harus berupa bilangan bulat positif."
                cursor.execute("SELECT * FROM products WHERE id = ?", (item["product_id"],))
                db_prod = cursor.fetchone()
                if not db_prod:
                    conn.rollback()
                    return False, f"Produk '{item['name']}' tidak ditemukan di database."
                if db_prod["stock"] < quantity:
                    conn.rollback()
                    return (
                        False,
                        f"Stok '{db_prod['name']}' tidak mencukupi (tersisa {db_prod['stock']}).",
                    )

                item_subtotal = float(db_prod["sell_price"]) * quantity
                item_cost_total = float(db_prod["cost_price"]) * quantity
                subtotal += item_subtotal
                total_cost += item_cost_total

                verified_items.append(
                    {
                        "product_id": db_prod["id"],
                        "sku": db_prod["sku"],
                        "product_name": db_prod["name"],
                        "qty": quantity,
                        "cost_price": float(db_prod["cost_price"]),
                        "sell_price": float(db_prod["sell_price"]),
                        "subtotal": item_subtotal,
                    }
                )

            if discount_type == "percent":
                discount_value = max(0.0, min(100.0, float(discount_value)))
            discount_amount = calculate_discount_amount(
                subtotal,
                discount_type,
                discount_value,
            )

            total_amount = max(0.0, subtotal - discount_amount)
            profit = total_amount - total_cost

            if amount_paid < total_amount:
                conn.rollback()
                return False, "Nominal pembayaran kurang dari Total Bayar."

            change_amount = amount_paid - total_amount
            invoice_no = self._generate_invoice_no(cursor)
            tx_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute(
                """
                INSERT INTO transactions (
                    invoice_no, transaction_date, cashier_name, subtotal,
                    discount_type, discount_value, discount_amount,
                    total_amount, total_cost, profit, payment_method,
                    amount_paid, change_amount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_no,
                    tx_date,
                    cashier_name,
                    subtotal,
                    discount_type,
                    discount_value,
                    discount_amount,
                    total_amount,
                    total_cost,
                    profit,
                    payment_method,
                    amount_paid,
                    change_amount,
                ),
            )
            transaction_id = cursor.lastrowid

            for v_item in verified_items:
                cursor.execute(
                    """
                    INSERT INTO transaction_items (
                        transaction_id, product_id, sku, product_name,
                        qty, cost_price, sell_price, subtotal
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        transaction_id,
                        v_item["product_id"],
                        v_item["sku"],
                        v_item["product_name"],
                        v_item["qty"],
                        v_item["cost_price"],
                        v_item["sell_price"],
                        v_item["subtotal"],
                    ),
                )
                cursor.execute(
                    "UPDATE products SET stock = stock - ?, updated_at = ? WHERE id = ?",
                    (v_item["qty"], tx_date, v_item["product_id"]),
                )

            conn.commit()

            receipt_data = {
                "invoice_no": invoice_no,
                "transaction_date": tx_date,
                "cashier_name": cashier_name,
                "items": verified_items,
                "subtotal": subtotal,
                "discount_type": discount_type,
                "discount_value": discount_value,
                "discount_amount": discount_amount,
                "total_amount": total_amount,
                "payment_method": payment_method,
                "amount_paid": amount_paid,
                "change_amount": change_amount,
            }
            return True, receipt_data
        except Exception as exc:
            conn.rollback()
            return False, f"Gagal menyimpan transaksi: {exc}"
        finally:
            conn.close()

    def get_transactions_by_date_range(
        self, start_date: str, end_date: str
    ) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM transactions
                WHERE DATE(transaction_date) BETWEEN DATE(?) AND DATE(?)
                ORDER BY transaction_date DESC
                """,
                (start_date, end_date),
            )
            transactions = [dict(row) for row in cursor.fetchall()]

            for tx in transactions:
                cursor.execute(
                    "SELECT * FROM transaction_items WHERE transaction_id = ?",
                    (tx["id"],),
                )
                tx["items"] = [dict(i) for i in cursor.fetchall()]
            return transactions

    # ==================== ANALITIK DASHBOARD ====================

    def get_today_summary(self) -> Dict[str, Any]:
        today_str = datetime.now().strftime("%Y-%m-%d")
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(total_amount), 0) AS omzet,
                    COUNT(id) AS total_transactions,
                    COALESCE(SUM(profit), 0) AS net_profit
                FROM transactions
                WHERE DATE(transaction_date) = DATE(?)
                """,
                (today_str,),
            )
            row = dict(cursor.fetchone())
            cursor.execute("SELECT COUNT(*) FROM products WHERE stock < 5")
            row["low_stock_count"] = cursor.fetchone()[0]
            return row

    def get_sales_trend(self, days: int = 7) -> List[Dict[str, Any]]:
        today = datetime.now().date()
        start_day = today - timedelta(days=days - 1)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    DATE(transaction_date) AS tx_day,
                    COALESCE(SUM(total_amount), 0) AS omzet,
                    COALESCE(SUM(profit), 0) AS profit
                FROM transactions
                WHERE DATE(transaction_date) BETWEEN DATE(?) AND DATE(?)
                GROUP BY DATE(transaction_date)
                """,
                (start_day.isoformat(), today.isoformat()),
            )
            db_map = {row["tx_day"]: dict(row) for row in cursor.fetchall()}

        trend: List[Dict[str, Any]] = []
        for i in range(days):
            current_day = start_day + timedelta(days=i)
            iso_key = current_day.isoformat()
            label = current_day.strftime("%d/%m")
            if iso_key in db_map:
                trend.append(
                    {
                        "date_label": label,
                        "omzet": float(db_map[iso_key]["omzet"]),
                        "profit": float(db_map[iso_key]["profit"]),
                    }
                )
            else:
                trend.append({"date_label": label, "omzet": 0.0, "profit": 0.0})
        return trend

    def get_top_products(self, limit: int = 5) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    product_name,
                    SUM(qty) AS total_qty,
                    SUM(subtotal) AS total_revenue
                FROM transaction_items
                GROUP BY sku, product_name
                ORDER BY total_qty DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]