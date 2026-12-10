# KIRA POS

Aplikasi kasir desktop offline untuk toko ritel dan usaha kecil. KIRA POS mengelola produk, stok, transaksi, pembayaran, barcode, dan laporan penjualan dalam satu aplikasi.

## Fitur

- Kasir dengan pencarian produk dan input barcode/SKU
- Pengelolaan produk, harga, kategori, dan stok
- Peringatan stok menipis dan stok habis
- Diskon nominal atau persentase
- Pencatatan pembayaran tunai, QRIS, dan transfer
- Preview serta ekspor struk PDF untuk kertas thermal 58 mm dan 80 mm
- Pembuatan barcode produk dalam format PNG
- Dashboard omzet, transaksi, laba, tren penjualan, dan produk terlaris
- Impor produk dari Excel `.xlsx` serta ekspor laporan penjualan
- Pengaturan nama, alamat, telepon toko, dan pesan struk
- Penyimpanan data lokal menggunakan SQLite; aplikasi tidak memerlukan koneksi internet

> **Catatan pembayaran:** QRIS dan transfer dicatat secara manual. Aplikasi tidak terhubung ke penyedia pembayaran atau memverifikasi dana secara otomatis. Pastikan dana telah diterima sebelum mengonfirmasi pembayaran.

## Persyaratan

- Windows
- Python 3.10 atau lebih baru
- Tkinter (disertakan pada installer resmi Python untuk Windows)

Dependensi Python tercantum di [`requirements.txt`](./requirements.txt).

## Instalasi dan menjalankan

Buka PowerShell di folder proyek, lalu jalankan:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\main.py
```

Jika perintah `py` tidak tersedia, gunakan `python` untuk membuat virtual environment:

```powershell
python -m venv .venv
```

Saat pertama kali dijalankan, aplikasi membuat database `kasir_umkm.db` dan mengisi beberapa produk contoh.

## Akun awal

Pada database baru, tersedia akun demo berikut:

| Peran | Username | Password awal |
|---|---|---|
| Admin | `admin` | `admin123` |
| Kasir | `kasir` | `kasir123` |

Setiap akun demo wajib mengganti password saat login pertama. Jangan gunakan password awal untuk pemakaian operasional; buat password yang kuat dan jangan membagikannya.

## Penggunaan singkat

- **Admin:** Dashboard, Transaksi, Produk, dan Pengaturan Toko.
- **Kasir:** Transaksi.
- Untuk impor produk, gunakan template Excel yang disediakan dan simpan berkas sebagai `.xlsx`.
- Barcode PNG disimpan di `assets/barcodes/`; struk PDF disimpan di `receipts/`.
- Logo toko berada di `assets/logo.png`.

## Menjalankan pengujian

Dari folder proyek:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```