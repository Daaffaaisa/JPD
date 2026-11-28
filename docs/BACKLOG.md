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

## 3. Dialog `OptionsDialog` (tidak diubah di Tahap F-1)
- **Tab General — Integrasi Browser (`chrome`, `edge`, `firefox`, `opera` → `settings.data["browser_integration"]`)**: **Tersimpan tapi tidak dipakai** di runtime oleh server IPC desktop atau pendaftar native host.
- **Tab General — Pantau Clipboard (`cb_clipboard_var` → `settings.data["monitor_clipboard"]`)**: **Tersimpan tapi tidak dipakai** (tidak ada background watcher clipboard otomatis; `open_add_url_dialog` hanya membaca clipboard satu kali saat diklik).
- **Tab File Types — Ekstensi Berkas Otomatis (`exts_entry` → `settings.data["file_types"]`)**: **Tersimpan tapi tidak dipakai** oleh `app.py`, `engine.py`, maupun `server.py`.
- **Tab File Types — Pengecualian Situs (`exceptions_entry` → `settings.data["exceptions"]`)**: **Tersimpan tapi tidak dipakai** oleh aplikasi desktop (aturan blokir situs ekstensi dikelola di storage ekstensi browser).
- **Tab Save To — Direktori Sementara (`temp_entry` → `settings.data["temp_dir"]`)**: **Tersimpan tapi tidak dipakai** (`engine.py` selalu membuat direktori bagian `.idm_parts_{parts_count}` di sebelah `output_path`).
- **Tab Connection — Tipe / Kecepatan Sambungan (`conn_type_combo`)**: **Tidak terhubung & tidak tersimpan** (variabel lokal dekoratif tanpa pembacaan di `SettingsManager`).

### Kontrol `OptionsDialog` yang **Terhubung & Berfungsi**
- `language` (`id` / `en`)
- `autorun_startup` (Windows Registry Run key)
- `close_to_tray` & `start_minimized`
- `play_sound_on_complete` & `confirm_on_delete`
- `reduced_motion` & `opaque_mode`
- `category_paths` & `max_connections` (1–32 jalur)
- `autoclose_progress` *(tersimpan di settings; koneksi ke event selesai dialog progres di Tahap F-1c)*
- `show_complete_dialog` *(akan ditambah di Tahap F-1b bersama `"Don't show this again"`)*

## 4. Antrean Batch & Navigasi Jendela Utama (Kelompok 3)
- **Max simultaneous downloads** — Status: **Konstanta internal (`_manual_batch_max_concurrent = 3`), calon setelan masa depan di `Settings`**
  - Aksi batch (`Start all (N)` dan `Resume All`) membatasi maksimum 3 unduhan aktif secara bersamaan dan menempatkan sisanya sebagai `Queued` yang otomatis maju saat slot kosong (`Started 3 of N, M waiting`), sedangkan `Start` satu per satu tidak dibatasi. Direncanakan menjadi opsi konfigurasi pengguna (*Max simultaneous downloads*) di tab *Connection* / *General* pada iterasi berikutnya.
- **Menu bar tersembunyi: pertimbangkan tombol menu terlihat** — Status: **Evaluasi UX lanjutan**
  - Saat `classic_menubar = False`, menu utama (`Pause all`, `Resume all`, `Stop all`, ekspor/impor) diakses lewat klik kanan tombol hamburger (`☰`, dengan tooltip eksplisit kiri/kanan), sementara `Start all (N)` sudah ditampilkan langsung di toolbar kontekstual. Pertimbangkan tombol menu eksplisit (`⋯` / `Menu`) bila pengguna membutuhkan akses klik kiri langsung ke aksi menu lainnya.
