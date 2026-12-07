# Just Press Download — UI & Feature Backlog

Daftar fitur/kontrol UI yang teridentifikasi selama audit Tahap F-1 dan sengaja tidak ditampilkan atau belum dihubungkan ke logika runtime sampai ada implementasi backend penuh.

## 1. Dialog `New download` (`DownloadInfoDialog`)
- **Description (`desc_entry` / *"Add a description (optional)"*)** — Status: **Hanya UI / belum terhubung (disembunyikan)**
  - Kode widget dipertahankan di `src/jpd_gui/dialogs.py`, namun tidak ditampilkan sampai `DownloadTask`, `tasks.json`, dan panel `Details` mendukung penyimpanan & tampilan deskripsi berkas.
- **Tombol `+` Kategori (`btn_add_cat`)** — Status: **Tidak tersimpan permanen / tidak terhubung ke sidebar & daftar (disembunyikan)**
  - Saat ini hanya menambahkan item ke daftar dropdown dialog aktif dan mengarahkan lokasi simpan satu kali ke `Downloads/<NamaBaru>`. Sidebar & daftar tugas selalu mengelompokkan kategori secara otomatis berdasarkan ekstensi/URL lewat `JPDApp._detect_category` (7 kategori baku) dan dialog baru memuat ulang `CATEGORY_KEYS`. Perlu sistem kategori kustom persisten di `SettingsManager` + sidebar sebelum ditampilkan kembali.

## 2. Dialog `Download progress` (`DownloadProgressDialog` — Tab *When done* & Limiter)
- **Disconnect internet (`cb_disconnect_var`)** — Status: **Belum diimplementasikan (disembunyikan di F-1c)**
  - Memerlukan mekanisme pemutusan koneksi aman lintas adapter Windows tanpa merusak adaptor lokal.
- **Shut down computer (`cb_shutdown_var`)** — Status: **Belum diimplementasikan (disembunyikan di F-1c)**
  - Syarat wajib saat diimplementasikan nanti: harus menampilkan dialog hitung mundur (*countdown*) yang dapat dibatalkan pengguna sebelum eksekusi shutdown OS.
- **Auto-close progress (`cb_auto_close_var` & `settings.autoclose_progress`)** — Status: **Selesai & Teruji E2E (c3)**
  - Terhubung penuh dengan default global di Settings, override per dialog pada tab *When done*, dan sinkronisasi live hanya untuk dialog yang belum disentuh manual (didokumentasikan di `README.md`).

## 3. Dialog `Settings` (`OptionsDialog` — S2/S3/S4)
Seluruh kontrol di `OptionsDialog` (Tab *General*, *File Types*, *Save To*, dan *Connection*) telah **terhubung penuh ke runtime dan teruji E2E**; seluruh label *"Not active yet"* / *"Belum aktif"* beserta helper `_make_not_active_badge` & kunci `opt_badge_not_active` telah dihapus tuntas dari UI dan i18n:
- **Tab General — Integrasi Browser (`chrome`, `edge`, `firefox`, `opera`, `brave`, `other_chromium` → `settings.data["browser_integration"]`)**: **Terhubung & Teruji E2E (S3c + S4 Butir 5)** — selain penegakan sakelar di Native Messaging Host & Server IPC (S3c), Save kini menyinkronkan pendaftaran HKCU `NativeMessagingHosts\com.justpressdownload.host` secara idempoten (`src/jpd_core/browser_registry.py`) dengan cadangan `.reg`, perlindungan kunci milik proyek lain, status ringkas per chip (*Registered / Not registered / Conflict*), dan dialog konfirmasi *"Use this app"*. Terverifikasi langsung pada Edge, Chromium for Testing, Brave, dan Opera; Chrome konsumen & runtime ekstensi Firefox berstatus *tidak terverifikasi*.
- **Tab General — Pantau Clipboard (`cb_clipboard_var` → `settings.data["monitor_clipboard"]`)**: **Terhubung & Teruji E2E (S4 Butir 2)** — bawaan MATI untuk pengguna baru, dialog persetujuan privasi EN/ID saat dinyalakan, pemantau hemat CPU via Win32 `GetClipboardSequenceNumber` (~700 ms, `CF_UNICODETEXT` ≤ 4096 karakter, nol logging, aktif di tray, `after_cancel` saat dimatikan), mengenali `file_types` & URL Stream HD offline (tanpa jaringan) serta mengecualikan `exceptions`, membuka `DownloadInfoDialog` tanpa auto-start, anti self-trigger (`mark_internal_clipboard_copy`), dedup, antrean maks 1 saat modal terbuka, pelindung `Enter`/`Space` 500 ms, dan melewati popup saat aplikasi lain layar penuh.
- **Tab File Types — Ekstensi Berkas Otomatis (`exts_entry` → `settings.data["file_types"]`)**: **Terhubung & Teruji E2E (S4 Butir 1)** — matcher satu sumber di `src/jpd_core/rules.py` (spasi/baris baru, tidak peka huruf besar-kecil, `fnmatch` `R0*`), validasi inline di Settings (menahan Save & loncat ke tab *File types*), sinkron live ke ekstensi via `GET /api/rules` ber-token dengan cache & cadangan offline, terverifikasi pada Node VM dan Chromium nyata.
- **Tab File Types — Pengecualian Situs (`exceptions_entry` → `settings.data["exceptions"]`)**: **Terhubung & Teruji E2E (S4 Butir 1)** — pencocokan hostname saja (mengabaikan skema, userinfo, port, path, query), subdomain bertingkat, normalisasi IDN punycode, validasi inline menolak URL penuh/path/`*` telanjang; ditegakkan di server, ekstensi, clipboard, dan protokol (`auto_start=False`).
- **Tab Save To — Direktori Sementara (`temp_entry` → `settings.data["temp_dir"]`)**: **Terhubung & Teruji E2E (S4 Butir 3)** — menyimpan `.jpd_<task_id>` di `<temp_dir>` (bila kosong jatuh ke folder output), validasi inline di Settings & pra-unduhan, resume tetap menemukan bagian lama meski `temp_dir` diubah di tengah unduhan (`task.parts_dir`), cek ruang disk tujuan & verifikasi ukuran akhir sebelum menghapus bagian, penggabungan lintas-drive (`EXDEV`) & path panjang (`\\?\`), pembersihan batal/hapus/orphan startup aman, dan penolakan symlink/junction.
- **Tab Connection — Tipe / Kecepatan Sambungan (`connection_type`: `high`/`medium`/`low`)**: **Terhubung & Teruji E2E (S4 Butir 4)** — preset satu sumber (`high` 8/15 dtk · 3 · 0,3; `medium` 10/30 dtk · 5 · 0,75; `low` 15/60 dtk · 8 · 1,5; nilai rusak jatuh ke `high`) ditegakkan di `probe_info`, unduhan baru (multi-bagian, satu koneksi, & Stream HD `yt-dlp`), dan resume tanpa mengubah `max_connections`; teruji dengan server lokal lambat/hang/flaky.

### Daftar Ringkas Kontrol `OptionsDialog` yang **Terhubung & Teruji E2E (S2b / S3 / c3 / S4)**
- `language` (`id` / `en`, diterapkan penuh ke jendela utama & seluruh dialog saat *Save*)
- `autorun_startup` (Windows Registry `HKCU\...\Run`, default MATI)
- `close_to_tray` & `start_minimized`
- `play_sound_on_complete` & `confirm_on_delete`
- `autoclose_progress` (default global + override per dialog + sinkronisasi live)
- `show_complete_dialog` (termasuk *"Don't show this again"*)
- `reduced_motion` & `opaque_mode`
- `browser_integration` (penegakan host/server + pendaftaran HKCU per browser + status/konflik) & `monitor_clipboard` (default MATI + dialog persetujuan)
- `file_types` & `exceptions` (matcher bersama + validasi inline + sinkron `/api/rules`)
- `category_paths` (7 kategori kanonik + migrasi kunci ganda) & `temp_dir` (validasi inline + path panjang + lintas drive)
- `connection_type` (`high`/`medium`/`low`), `max_connections` (`8`/`16`/`24`/`32`), & `max_simultaneous_downloads` (*Max simultaneous downloads* / *Maks. unduhan bersamaan* di tab *Connection*, pilihan `1–5` bawaan `3`, diterapkan langsung ke Penjadwal Slot Pusat)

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
  - Tambahkan tombol/tab *"Third-Party Notices / Lisensi Pihak Ketiga"* pada dialog `About` (`JPDApp._show_about`) yang membuka penampil teks `THIRD_PARTY_NOTICES.txt` secara *read-only* beserta versi aplikasi, versi `yt-dlp`, dan status `ffmpeg`.

## 6. Penandatanganan Kode Windows Gratis Sumber Terbuka (SignPath Foundation)
- **Status:** Menunggu publikasi repositori publik & pemenuhan syarat organisasi
- **Persyaratan SignPath Foundation untuk proyek OSS:**
  1. Repositori publik aktif di GitHub dengan lisensi yang disetujui OSI (**MIT** — sudah disiapkan di `LICENSE`).
  2. Kebijakan keamanan publik (`SECURITY.md`), kebijakan privasi publik (`docs/PRIVACY.md`), dan daftar kode/maintainer yang transparan.
  3. Alur rilis otomatis dan dapat direproduksi di GitHub Actions (`.github/workflows/release.yml` — saat ini menghasilkan artefak *unsigned* `.zip` + `SHA256SUMS.txt` yang siap dihubungkan ke langkah `signpath/github-action-submit-signing-request` setelah disetujui).
  4. Kebijakan persetujuan (*approver*) penandatanganan terpisah dari pemicu build CI agar rilis yang ditandatangani diverifikasi oleh maintainer sebelum diterbitkan.
  5. Catatan: Penandatanganan kode melalui SignPath Foundation secara bertahap membangun reputasi Microsoft Defender SmartScreen untuk `JustPressDownload.exe` dan `JustPressDownloadHost.exe` tanpa biaya sertifikat EV komersial.

## 7. Pra-Publikasi: Uji Kering GitHub Actions CI di Repositori Privat
- **Status:** **Wajib sebelum publikasi publik**
- **Catatan:** Alur GitHub Actions CI (`.github/workflows/ci.yml` dan `.github/workflows/release.yml`) **belum pernah dijalankan di runner GitHub Actions sungguhan** (baru disimulasikan secara lokal pada hasil ekspor publik). Sebelum menerbitkan repositori publik:
  1. Buat repositori **private** sementara di GitHub dari hasil ekspor bersih (`scripts/export_public_repo.py --strict`).
  2. Jalankan workflow GitHub Actions (`ci.yml` dan dry-run `release.yml`) pada runner Windows resmi GitHub (`windows-latest`).
  3. Perbaiki setiap tes, dependensi, atau langkah build yang gagal di runner sungguhan hingga seluruh job hijau penuh sebelum mengubah repositori menjadi publik atau memublikasikan repositori final.

## 8. Strategi Distribusi `ffmpeg` (Varian LGPL Dibundel pada Artefak Rilis)
- **Status:** **Keputusan disetujui pengguna — dijadwalkan pada tahap distribusi / rilis (bukan di repositori git)**
- **Spesifikasi Wajib:**
  1. **Varian & Versi Tersemat:** Gunakan build **LGPL shared** (`ffmpeg` + `ffprobe` + DLL berdampingan) dengan **versi rilis tertentu yang disematkan** (mis. `ffmpeg-7.1.x-essentials_shared` / rilis LGPL ber-tag tetap — **dilarang** memakai `master-latest` atau URL bergeser).
  2. **Integritas & Sumber Pengunduhan:** Biner `ffmpeg` **tidak pernah di-commit ke git**. Skrip rilis / `.github/workflows/release.yml` mengunduh arsip versi tersemat saat build rilis dan memverifikasi **checksum SHA-256** secara ketat sebelum ekstraksi.
  3. **Tata Letak Shared DLL (Kepatuhan LGPL Relinking):** Sertakan `ffmpeg.exe`, `ffprobe.exe`, dan pustaka **DLL berdampingan** di dalam folder distribusi aplikasi (`--onedir`) sehingga pengguna akhir dapat mengganti/memperbarui pustaka LGPL secara mandiri.
  4. **Lisensi & Tautan Kode Sumber:** Cantumkan teks penuh lisensi **LGPL** serta **tautan kode sumber persis untuk versi yang sama** di `THIRD_PARTY_NOTICES.txt`.
  5. **Gerbang Verifikasi CI:** Workflow CI/rilis wajib menjalankan `ffmpeg -version` pada biner yang dibundel dan memverifikasi keluarannya **tidak mengandung `--enable-gpl`** dan **tidak mengandung `--enable-nonfree`**.
  6. **Deteksi Cadangan & Pengaturan Pengguna:** Resolusi runtime memeriksa biner yang dibundel terlebih dahulu, dengan **deteksi `ffmpeg` di `PATH` sebagai cadangan**, serta menyediakan pengaturan di `Settings` bagi pengguna untuk memilih **"Pakai `ffmpeg` saya sendiri"** (*Use my own ffmpeg*).
  7. **Pelaporan Ukuran & Pengujian Stream HD:** Laporkan ukuran artefak rilis `.zip` **sebelum dan sesudah** pembundelan `ffmpeg`, serta jalankan rangkaian tes E2E **Stream HD** menggunakan biner `ffmpeg` yang dibundel.

## 9. Tindakan Sistem Pasca-Unduh (Disconnect & Shutdown)
- **Status:** **Ditunda — sengaja tidak ditampilkan di UI tab *When done* (`Saat selesai`)**
- **Catatan:** Aksi tingkat sistem operasi/jaringan (**Putus koneksi / Disconnect** dan **Matikan komputer / Shutdown**) tidak ditampilkan pada tab *When done* di `DownloadProgressDialog` karena membutuhkan penanganan izin OS, pembatalan aman (*countdown* dengan tombol Batal), dan proteksi agar tidak memicu aksi destruktif tanpa konfirmasi eksplisit. Tab *When done* hanya menampilkan kontrol yang benar-benar berfungsi (*auto-close* dialog progres).
