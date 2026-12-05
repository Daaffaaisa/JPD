# Panduan `scripts/repro_s3b_real_clicks.py` & Checklist Uji Manual 10 Langkah

Dokumen ini menjelaskan cara menjalankan skrip verifikasi klik nyata satu perintah di desktop Windows interaktif serta daftar periksa uji manual 10 langkah untuk perilaku **Pause / Resume / Antrean / Pemberitahuan (S3b Kelompok 1–5)**.

---

## 1. Perintah Eksekusi (Satu Perintah)

Dari root repositori:

```powershell
uv run python scripts/repro_s3b_real_clicks.py
```

*(Atau langsung dengan virtualenv lokal: `.\.venv\Scripts\python.exe scripts\repro_s3b_real_clicks.py`. Bila sedang tanpa internet, tambahkan `--offline-only`.)*

---

## 2. Prasyarat

1. **Sesi desktop Windows interaktif yang aktif (tidak terkunci / bukan layar Lock):** agar API OS `SendInput` dan `SetCursorPos` diizinkan menggerakkan kursor dan mengirim klik/tombol fisik (`VK_SPACE`) ke jendela `Just Press Download`.
2. **Jangan menggerakkan mouse atau berpindah jendela** selama skrip berjalan (~20–35 detik).
3. **Koneksi internet aktif** untuk pemeriksaan langkah ke-5 terhadap cermin publik `cdimage.ubuntu.com` (~`5,63 MiB`), atau gunakan `--offline-only`.

---

## 3. Jaminan Keamanan Data & Kuota

- **Tidak pernah menyentuh `settings.json` atau `tasks.json` asli pengguna:** skrip menghitung sidik jari SHA-256 `~/.idm_clone/settings.json` dan `~/.idm_clone/tasks.json` sebelum dan sesudah berjalan, mengalihkan seluruh konfigurasi & berkas unduhan ke direktori sementara `tempfile.TemporaryDirectory(prefix="jpd_repro_s3b_")` yang dihapus otomatis saat selesai, lalu memverifikasi kedua berkas asli pengguna tidak berubah satu byte pun.
- **Batas unduhan publik ketat (`~5,63 MiB`, jauh di bawah batas `~30 MB`):** hanya mengunduh berkas metadata kecil `ubuntu-24.04.3-live-server-arm64+largemem.iso.zsync` (`5.904.863` byte) dengan batas pengaman keras `<= 15 MiB`.

---

## 4. Cara Membaca Laporan Output

Di akhir eksekusi, skrip mencetak ringkasan seperti berikut:

```text
============================================================================
JUST PRESS DOWNLOAD — S3b REAL-CLICK VERIFICATION REPORT
============================================================================
Input driver mode     : WIN32_SENDINPUT (... OS events)
Public data downloaded: 5.63 MiB (cap <= 15.00 MiB / ~30 MB)
Real settings.json    : UNTOUCHED (verified SHA-256)
----------------------------------------------------------------------------
  [PASS] 1. Add URL -> Download later -> Start all (1) -> ...
  [PASS] 2. Start all click + Space Pause/Resume + Last event -> ...
  [PASS] 3. Non-Range Pause/Resume honest restart notice -> ...
  [PASS] 4. Narrow 840x500 toolbar fit + Batch cap (3 of 4) -> ...
  [PASS] 5. Live public Ubuntu CDN (5.63 MiB) Pause -> Resume -> ...
  [PASS] 6. User ~/.idm_clone/settings.json & tasks.json untouched -> ...
============================================================================
OVERALL RESULT: ALL CHECKS PASSED (exit 0)
============================================================================
```

- **`Input driver mode: WIN32_SENDINPUT`:** membuktikan klik mouse dan tombol keyboard benar-benar dikirim melalui input tingkat OS Windows (bukan sekadar pemanggilan fungsi internal).
- **`Real settings.json: UNTOUCHED`:** membuktikan konfigurasi dan daftar tugas asli Anda tetap utuh.
- **`OVERALL RESULT: ALL CHECKS PASSED (exit 0)`:** seluruh 6 pemeriksaan lulus (`$LASTEXITCODE == 0`). Bila ada `[FAIL]`, baris terkait menampilkan alasan kegagalan spesifik dan kode keluar bernilai `1`.

---

## 5. Checklist Uji Manual 10 Langkah

1. **Tambah ke Antrean & Tombol `Start all (N)`:** Klik `+ Add URL`, masukkan tautan berkas ukuran sedang, lalu pilih **Download later** pada dialog *New download*. Pastikan baris berstatus `Queued`, tombol utama menampilkan `Start` (bukan `Pause`), dan tombol **`Start all (1)` / `Mulai semua (1)`** di toolbar kontekstual aktif walau tidak ada baris yang dipilih.
2. **Batas Konkurensi Batch (`Start all` = maks. 3 aktif):** Tambahkan 5 item dengan **Download later** (`Start all (5)`), lalu klik **`Start all (5)`**. Pastikan tepat 3 item langsung `Downloading`, 2 item tetap `Queued`, status bar menampilkan *"Started 3 of 5, 2 waiting"* / *"Memulai 3 dari 5, 2 menunggu"*, dan item ke-4/ke-5 maju otomatis saat slot selesai.
3. **Pintasan `Space` pada Tabel (Tunggal & Campuran):** Pilih baris `Downloading` lalu tekan `Space` -> berubah jadi `Paused`; tekan `Space` lagi -> melanjutkan (`Resumed from xx%`). Pilih bersamaan 1 baris `Downloading` + 1 baris `Queued` lalu tekan `Space` -> hanya baris `Downloading` yang dijeda, baris `Queued` tetap `Queued`.
4. **Pintasan `Enter` & Klik Dua Kali per Status:** Uji `Enter` dan klik ganda pada baris: `Downloading` membuka/menutup panel **Details** (tidak membuka folder); `Paused`/`Failed` melanjutkan unduhan; `Queued` memulai unduhan; `Completed` membuka berkas hasil unduhan.
5. **Pemberitahuan Terlihat di Semua Lokasi:** Setelah *Pause -> Resume*, pastikan alasan (*"Resumed from xx%"* atau alasan *restart*) terlihat di: (a) baris *notice* dialog progres, (b) status bar bawah (klik teks *notice* bila terpotong elipsis untuk membaca penuh), (c) tooltip saat kursor diarahkan ke kolom **Status**, dan (d) baris **Last event** di panel **Details** (bertahan minimal 5 detik).
6. **Jendela Minimum `840x500` & Tooltip Hamburger:** Kecilkan jendela ke ukuran minimum (`840x500`). Pastikan `Start all (N)` beralih rapi ke mode ikon kompak (tanpa terpotong di tepi kanan) dengan tooltip penuh *"Start all queued downloads"*, dan arahkan kursor ke tombol `☰` untuk memastikan tooltip *"Left click: toggle sidebar, Right click: menu"* muncul.
7. **Aksi `Resume all` dari Menu Tray & Klik Kanan Hamburger:** Jeda atau gagalkan beberapa unduhan, lalu klik kanan ikon aplikasi di **System Tray** -> pilih **Resume all** (atau klik kanan ikon `☰` -> *Downloads -> Resume All*). Pastikan item `Paused` dan `Failed` ikut dijalankan mengikuti batas 3 unduhan paralel.
8. **Klik `Pause` lalu `Resume` Sangat Cepat (*Single-Writer*):** Pada unduhan aktif dari server agak lambat, klik `Pause` lalu segera klik `Resume` berulang cepat. Pastikan tidak pernah muncul dua pekerja yang merusak berkas *part* (bila pekerja lama masih menutup koneksi, muncul pesan jujur *"Still stopping, try again"* / *"Masih menghentikan, coba lagi"*).
9. **Putus Jaringan / Server Tanpa `Range`:** Matikan Wi-Fi/jaringan sesaat di tengah unduhan `Range` -> status menjadi `Failed` dengan pesan jelas (*"Connection closed mid-transfer, resume available"* atau *"Server timed out (no response), resume available"*); nyalakan kembali lalu klik `Retry`/`Resume` -> unduhan lanjut dari progres tersimpan tanpa mengulang dari 0%.
10. **Stream HD (Audio Kedua & Penggabungan `ffmpeg`) + Ganti Bahasa Live:** Unduh video Stream HD (video+audio terpisah), jeda saat fase paruh akhir (audio kedua) lalu lanjutkan -> lanjut ke penggabungan `ffmpeg`; coba klik `Pause` tepat saat status `Merging` -> muncul pesan *"Finishing merge, cannot pause now"* dan berkas `.mp4` tetap selesai utuh dengan suara & gambar. Buka **Settings**, ganti bahasa ID <-> EN lalu klik **Save** -> seluruh label utama, `Start all (N)`, dan *notice* ikut berganti bahasa seketika.
