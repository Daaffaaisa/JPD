# Just Press Download — UI & Feature Backlog

Daftar fitur/kontrol UI yang teridentifikasi selama audit Tahap F-1 dan sengaja tidak ditampilkan atau belum dihubungkan ke logika runtime sampai ada implementasi backend penuh.

## 1. Dialog `New download` (`DownloadInfoDialog`)
- **Description (`desc_entry` / *"Add a description (optional)"*)** — Status: **Hanya UI / belum terhubung (disembunyikan)**
  - Kode widget dipertahankan di `src/idm_gui/dialogs.py`, namun tidak ditampilkan sampai `DownloadTask`, `tasks.json`, dan panel `Details` mendukung penyimpanan & tampilan deskripsi berkas.
- **Tombol `+` Kategori (`btn_add_cat`)** — Status: **Tidak tersimpan permanen / tidak terhubung ke sidebar & daftar (disembunyikan)**
  - Saat ini hanya menambahkan item ke daftar dropdown dialog aktif dan mengarahkan lokasi simpan satu kali ke `Downloads/<NamaBaru>`. Sidebar & daftar tugas selalu mengelompokkan kategori secara otomatis berdasarkan ekstensi/URL lewat `IDMGUIApp._detect_category` (7 kategori baku) dan dialog baru memuat ulang `CATEGORY_KEYS`. Perlu sistem kategori kustom persisten di `SettingsManager` + sidebar sebelum ditampilkan kembali.

## 2. Dialog `Download progress` (`DownloadProgressDialog` — Tab *When done* & Limiter)
- **Disconnect internet (`cb_disconnect_var`)** — Status: **Belum diimplementasikan (disembunyikan di F-1c)**
  - Memerlukan mekanisme pemutusan koneksi aman lintas adapter Windows tanpa merusak adaptor lokal.
- **Shut down computer (`cb_shutdown_var`)** — Status: **Belum diimplementasikan (disembunyikan di F-1c)**
  - Syarat wajib saat diimplementasikan nanti: harus menampilkan dialog hitung mundur (*countdown*) yang dapat dibatalkan pengguna sebelum eksekusi shutdown OS.
- **Auto-close progress (`cb_auto_close_var` & `settings.autoclose_progress`)** — Status: **Akan dihubungkan di Tahap F-1c**
  - Saat ini `_on_download_complete` menutup dialog progres tanpa memeriksa preferensi `cb_auto_close_var` / `autoclose_progress`.

## 3. Dialog `Settings` (`OptionsDialog` — S2/S3 vs dijadwalkan S4)
- **Tab General — Integrasi Browser (`chrome`, `edge`, `firefox`, `opera`, `brave`, `other_chromium` → `settings.data["browser_integration"]`)**: **Tersimpan di `Settings` dan ditegakkan di Native Messaging Host + Server IPC (S3c Butir 2)**.
- **Tab General — Pantau Clipboard (`cb_clipboard_var` → `settings.data["monitor_clipboard"]`)**: **Tersimpan di `Settings`, background watcher otomatis dijadwalkan S4** (`open_add_url_dialog` saat ini membaca clipboard satu kali saat dibuka).
- **Tab File Types — Ekstensi Berkas Otomatis (`exts_entry` → `settings.data["file_types"]`)**: **Tersimpan & tervalidasi inline di `Settings`, pencocokan `fnmatch` runtime dijadwalkan S4**.
- **Tab File Types — Pengecualian Situs (`exceptions_entry` → `settings.data["exceptions"]`)**: **Tersimpan & tervalidasi inline di `Settings`, penyaringan domain `fnmatch` runtime dijadwalkan S4**.
- **Tab Save To — Direktori Sementara (`temp_entry` → `settings.data["temp_dir"]`)**: **Tersimpan di `Settings`, penempatan direktori `.jpd_<task_id>` ke `temp_dir` dijadwalkan S4**.
- **Tab Connection — Tipe / Kecepatan Sambungan (`connection_type`: `high`/`medium`/`low`)**: **Tersimpan di `Settings` & preset timeout/retry sudah dibaca di `app.py`, verifikasi E2E penuh dijadwalkan S4**.

### Kontrol `OptionsDialog` yang **Terhubung & Teruji E2E (S2b / S3)**
- `language` (`id` / `en`, diterapkan penuh ke jendela utama & seluruh dialog saat *Save*)
- `autorun_startup` (Windows Registry `HKCU\...\Run`)
- `close_to_tray` & `start_minimized`
- `play_sound_on_complete` & `confirm_on_delete`
- `reduced_motion` & `opaque_mode`
- `category_paths` (7 kategori kanonik + migrasi kunci ganda), `max_connections` (dinormalisasi ke `8`/`16`/`24`/`32`), & `max_simultaneous_downloads` (*Max simultaneous downloads* / *Maks. unduhan bersamaan* di tab *Connection*, pilihan `1–5` bawaan `3`, diterapkan langsung ke Penjadwal Slot Pusat)
- `show_complete_dialog` (termasuk *"Don't show this again"*)
- `autoclose_progress` *(tersimpan di settings; koneksi ke penutupan otomatis dialog progres ditunda ke (c3) dengan kontrak `xfail(strict=True)`)*

## 4. Navigasi Jendela Utama & Keamanan IPC (Kelompok 3–5 & S3c)
- **Menu bar tersembunyi: pertimbangkan tombol menu terlihat** — Status: **Evaluasi UX lanjutan**
  - Saat `classic_menubar = False`, menu utama (`Pause all`, `Resume all`, `Stop all`, ekspor/impor) diakses lewat klik kanan tombol hamburger (`☰`, dengan tooltip eksplisit kiri/kanan), sementara `Start all (N)` sudah ditampilkan langsung di toolbar kontekstual. Pertimbangkan tombol menu eksplisit (`⋯` / `Menu`) bila pengguna membutuhkan akses klik kiri langsung ke aksi menu lainnya.
- **Keamanan Server IPC Loopback, Bukti Kepemilikan Port, Protokol `.exe`, & Sanitasi Log (`LocalDownloadServer`)** — Status: **Selesai & Teruji E2E (Tahap S3c, lihat `docs/SECURITY.md`)**
  - Pengamanan penuh `127.0.0.1:19900` dengan `SO_EXCLUSIVEADDRUSE`, penolakan port sibuk tanpa fallback port acak, bukti kepemilikan HMAC `/api/ping?nonce=...`, token `X-JPD-Token` per browser, allowlist ekstensi satu sumber (`manifests/extension_allowlist.json`), protokol `justpressdownload://` khusus `.exe`, dan pembersihan rahasia log global.
- **Konfigurasi Port IPC Alternatif yang Ditandatangani (`signed ipc_port`)** — Status: **Usulan desain siap, menunggu persetujuan pengguna**
  - Bila di masa depan pengguna membutuhkan port selain `19900` karena bentrok permanen dengan perangkat lunak lain, aplikasi dapat menyimpan nomor port pilihan pengguna di `settings.json` beserta tanda tangan `HMAC-SHA256(ipc_secret, "jpd-port-v1|" + port)` yang hanya dibagikan lewat Native Messaging `get_token` (tanpa penemuan port acak otomatis).
- **Opsi Tersembunyi Mark of the Web (`settings.data["write_motw_zone_identifier"]`)** — Status: **Aktif di backend (bawaan `true`), tanpa kontrol UI**
  - Setiap berkas hasil unduhan (multi-bagian, satu koneksi, dan Stream HD) otomatis diberi aliran NTFS `:Zone.Identifier` (`ZoneId=3`, `HostUrl`/`ReferrerUrl` tanpa query string maupun userinfo). Penonaktifan hanya tersedia lewat kunci `write_motw_zone_identifier: false` di `settings.json`; sakelar UI di `OptionsDialog` sengaja tidak ditampilkan agar perlindungan SmartScreen/Attachment Manager tetap aktif secara bawaan.

## 5. Sanitasi Riwayat Git Sebelum Publikasi Repositori & Dialog `About`
- **Pembersihan Riwayat Git dari Aset Pihak Ketiga & Tangkapan Layar Pribadi** — Status: **MENUNGGU PERSETUJUAN PENGGUNA (JANGAN dieksekusi tanpa OK eksplisit)**
  - Ke-9 aset gambar lama milik Tonec (`extension/images/{logoTonec.gif,headTitle.gif,headBkgd.gif,logo16.png,logo16x.png,logo32.png,logo32x.png,logo48.png,logo128.png}`) telah dihapus dari *working tree* pada Langkah 0b, namun objek blob-nya masih tersimpan di commit historis Git lokal. Selain itu, folder `screenshots/` memuat tangkapan layar penuh desktop `1920x1080` (`screenshots/exe_running_verification.png`, `screenshots/jpd_exe_running.png`) yang menampilkan taskbar/lingkungan pribadi pengguna.
  - **Opsi 1 (Direkomendasikan bila riwayat commit internal tidak perlu dipublikasikan):** Buat repositori publik baru yang bersih (*clean-slate initial commit*) dari *snapshot* kode yang sudah lulus audit branding & nama produk final, sementara repositori kerja ini tetap disimpan privat sebagai arsip rekayasa. Risiko kehilangan riwayat audit lokal = **0**.
  - **Opsi 2 (Bila riwayat commit ingin dipertahankan di repositori publik):** Jalankan `git filter-repo` pada salinan klon baru (setelah mencadangkan bundel penuh `git bundle create backup_pre_filter.bundle --all`):
    ```powershell
    git filter-repo --invert-paths `
      --path extension/images/logoTonec.gif `
      --path extension/images/headTitle.gif `
      --path extension/images/headBkgd.gif `
      --path extension/images/logo16.png `
      --path extension/images/logo16x.png `
      --path extension/images/logo32.png `
      --path extension/images/logo32x.png `
      --path extension/images/logo48.png `
      --path extension/images/logo128.png `
      --path screenshots/exe_running_verification.png `
      --path screenshots/jpd_exe_running.png
    ```
- **Dialog `About` — Penampil Lisensi Pihak Ketiga (`THIRD_PARTY_NOTICES.txt`)** — Status: **Terjadwal bersama finalisasi nama produk**
  - Tambahkan tombol/tab *"Third-Party Notices / Lisensi Pihak Ketiga"* pada dialog `About` (`IDMGUIApp._show_about`) yang membuka penampil teks `THIRD_PARTY_NOTICES.txt` secara *read-only* beserta versi aplikasi, versi `yt-dlp`, dan status `ffmpeg`.
